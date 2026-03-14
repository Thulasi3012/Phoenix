from datetime import datetime, timezone
import time
from services.apex_service import ApexService
from worker import perform_transcription_task
from config.config import AppConfig
from services.file_service import FileService
from auth.auth_handler import JWTBearer
from log.logger import getAppLogger
from models.common.framework_models import ReturnModel, StatusModel, StatusModelTRX
from models.input.login_input_model import LoginInputModel
from models.output.login_output_model import LoginOutputModel
from models.constants.file_format_types import FileFormatTrxZip, FileFormatType, FileFormatCaseTestifyZip
from models.constants.payload_types import PayloadTypesEnum
from models.constants.error_codes import ErrorCodesEnum
from fastapi import FastAPI, File, Request, UploadFile, Form
from fastapi.responses import JSONResponse, FileResponse
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.params import Depends
from services.auth_service import AuthService
from sqlalchemy.orm import Session
from services.db_service import DbService, get_session
from services.task_record_service import TaskRecordService
from services.error_service import TRXErrorService
from services.request_service import CaseTestifyRequestService
from typing import List, Optional
import uvicorn
import json
from starlette.background import BackgroundTask
import os
import os.path
from pathlib import Path
import ast

# Init variables and classes
api_app = FastAPI()
log = getAppLogger()
app_config = AppConfig.get_config()

OPTIONAL_UTILITY_TOKEN = "kfhile298KDH75kaUSHLAWNnvbi430g8059w48jg"


def is_2d_list_of_int(lst):

    if not isinstance(lst, list):
        return False  # Not a list at all

    return all((isinstance(item, list) or isinstance(item, tuple)) for item in lst) and all(len(item) == 2 for item in lst) and all([isinstance(numb, int) for item in lst for numb in item])


@api_app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    log.error(f"Unhandled exception occured {exc.errors()}, body : {exc.body}")
    return JSONResponse(status_code=422, content=jsonable_encoder({"is_success": False, "external_message": "Invalid data presented to the API. Please check your input and try again.", "internal_message": "", "body": ""}))


@api_app.middleware("http")
async def add_process_time_header(request: Request, call_next):
    start_time = time.time()
    response = await call_next(request)
    t = time.time() - start_time
    log.info(f"Request for {request.url} is {t} sec")
    return response


@api_app.post("/login")
async def login(form_data: LoginInputModel) -> ReturnModel[LoginOutputModel]:
    return AuthService.do_login(form_data)

@api_app.post("/submit")
async def create_task(
    upload_file: UploadFile = File(...),
    skip_qac: bool = False,
    skip_pp: bool = False,
    skip_speaker_id: bool = False,
    requested_payload: int = 0,
    remote_channels: Optional[str] = Form(""),
    spk_per_channel: Optional[str] = Form(""),
    session: Session = Depends(get_session)
) -> ReturnModel[str]:

    # Auth bypassed for demo purposes
    token_information = {
        "user_name": "demo_user"
    }

    log.info(f"""Received /submit call from {token_information["user_name"]}
                    with incoming file name of {upload_file.filename},
                    with the following settings,
                    skip_qac = {skip_qac},
                    skip_pp = {skip_pp},
                    skip_speaker_id = {skip_speaker_id},
                    remote_channels = {remote_channels},
                    spk_per_channel = {spk_per_channel},
                    requested_payload = {requested_payload}"""
             )

    # ── Validate payload type ────────────────────────────────────────
    valid_submit_payload_type_values = [
        payload.value for payload in PayloadTypesEnum
        if payload.value != PayloadTypesEnum.Payload_CaseTestify.value
    ]
    if requested_payload not in valid_submit_payload_type_values:
        log.error(f"Unsupported requested_payload value was provided. Must be one of {valid_submit_payload_type_values}")
        return TaskRecordService.prepare_error_return_model(
            session,
            response_error_message="Invalid input parameter configuration",
            error_codes=[ErrorCodesEnum.ERR_INPUT_PARAMETER_ERROR]
        )

    # ── Validate remote_channels ─────────────────────────────────────
    warnings = []
    if len(remote_channels):
        channel_indexes = remote_channels.split(",")
        if not all([index.isdigit() for index in channel_indexes]):
            log.error("remote_channels incorrectly formatted.")
            return TaskRecordService.prepare_error_return_model(
                session,
                response_error_message="Invalid input parameter configuration",
                error_codes=[ErrorCodesEnum.ERR_INPUT_PARAMETER_ERROR]
            )

    # ── Validate spk_per_channel ─────────────────────────────────────
    if len(spk_per_channel):
        try:
            speaker_per_channel_list = ast.literal_eval(spk_per_channel)
        except Exception as e:
            log.error("spk_per_channel incorrectly formatted.")
            return TaskRecordService.prepare_error_return_model(
                session,
                response_error_message="Invalid input parameter configuration",
                error_codes=[ErrorCodesEnum.ERR_INPUT_PARAMETER_ERROR]
            )
        if not is_2d_list_of_int(speaker_per_channel_list):
            log.error("spk_per_channel incorrectly formatted.")
            return TaskRecordService.prepare_error_return_model(
                session,
                response_error_message="Invalid input parameter configuration",
                error_codes=[ErrorCodesEnum.ERR_INPUT_PARAMETER_ERROR]
            )
    else:
        speaker_per_channel_list = []

    # ── Create task record in DB ──────────────────────────────────────
    recorded_task = DbService.create_task_record(
        session, token_information, upload_file.filename,
        skip_qac, skip_pp, skip_speaker_id, remote_channels,
        requested_payload, json.dumps(speaker_per_channel_list)
    )
    if not recorded_task:
        return TaskRecordService.prepare_error_return_model(
            session,
            response_error_message="An error was encountered while creating a new task in our database.",
            error_codes=[ErrorCodesEnum.ERR_TASK_RECORD_ERROR]
        )

    # ── Upload audio file to Azure / local storage ────────────────────
    is_payload_type_with_and_without_diarization = (
        recorded_task.requested_payload ==
        PayloadTypesEnum.Payload_AudioPlainTextWithAndWithOutDiarizationEncrypted.value
    )
    files_info = FileService.store_audio_files(
        upload_file.file.read(),
        upload_file.filename,
        is_paylod_type_with_and_without_diarization=is_payload_type_with_and_without_diarization
    )
    for rec in files_info:
        if rec.file_errors:
            return TaskRecordService.prepare_error_return_model(
                session,
                response_error_message="Errors found while storing files",
                error_codes=rec.file_errors
            )

    if not any(rec.file_info__accepted == True for rec in files_info):
        log.error("No files were considered acceptable.")

    # ── Save file info to DB ──────────────────────────────────────────
    successful_files = DbService.add_files_to_db(
        session, recorded_task.task_id, recorded_task.creation_time, files_info
    )
    if successful_files is None:
        DbService.update_is_upload_acceptable(session, recorded_task.task_id, False)
        return TaskRecordService.prepare_error_return_model(
            session,
            response_error_message="An error was encountered while storing file information in the database.",
            error_codes=[ErrorCodesEnum.ERR_INPUT_FILE_ERROR]
        )

    entire_upload_was_acceptable = len(files_info) == len(successful_files)
    DbService.update_is_upload_acceptable(session, recorded_task.task_id, entire_upload_was_acceptable)

    if len(successful_files) == 0:
        return TaskRecordService.prepare_error_return_model(
            session,
            response_error_message="Invalid file(s) submitted.",
            error_codes=[ErrorCodesEnum.ERR_INPUT_FILE_ERROR]
        )

    # ── Validate file + payload type combinations ─────────────────────
    successful_files = [
        f for f in successful_files if f.__class__ != FileFormatTrxZip
    ]

    not_allowed_payloads_for_trx = [
        PayloadTypesEnum.Payload_OriginalAudioPlaintextEncryptedJson.value,
        PayloadTypesEnum.Payload_NoAudioNoPlaintextUnencryptedJson.value,
        PayloadTypesEnum.Payload_NoAudioPlaintextEncryptedJson.value,
        PayloadTypesEnum.Payload_AudioPlainTextWithAndWithOutDiarizationEncrypted,
    ]
    if not successful_files and requested_payload in not_allowed_payloads_for_trx:
        return TaskRecordService.prepare_error_return_model(
            session,
            response_error_message="Invalid file(s) submitted.",
            error_codes=[ErrorCodesEnum.ERR_INPUT_FILE_ERROR]
        )

    not_allowed_payloads_for_open = [
        PayloadTypesEnum.Payload_TRX_OriginalAudioPlaintextEncryptedJson.value,
        PayloadTypesEnum.Payload_TRX_SgmcaAudioNoPlaintextEncryptedJson.value,
        PayloadTypesEnum.Payload_TRX_SgmcaAudioPlaintextEncryptedJson.value
    ]
    if successful_files and requested_payload in not_allowed_payloads_for_open:
        return TaskRecordService.prepare_error_return_model(
            session,
            response_error_message="Invalid file(s) submitted.",
            error_codes=[ErrorCodesEnum.ERR_INPUT_FILE_ERROR]
        )

    # ── Collect Azure file paths from successful files ────────────────
    file_paths = [
        {
            "file_id": str(f.file_record.file_id),
            "file_path": f.file_record.input_file_to_transcribe_uri or f.file_record.input_file_uri
        }
        for f in successful_files
    ]

    # ── Publish job directly to asr-inference-queue via pika ──────────
    try:
        import pika

        credentials = pika.PlainCredentials("phoenix", "phoenix")
        parameters = pika.ConnectionParameters(
            host="localhost",
            port=5672,
            virtual_host="phoenix",
            credentials=credentials
        )
        connection = pika.BlockingConnection(parameters)
        channel = connection.channel()
        channel.queue_declare(queue="asr-inference-queue", durable=True)

        job_payload = {
            "task_id": recorded_task.task_id,
            "customer_id": token_information["user_name"],
            "file_paths": file_paths,
            "status": "ASR_Queued",
            "warnings": warnings,
            "DataBase":"Data Saved For Task ID: "+str(recorded_task.task_id),
            "config": {
                "skip_qac": skip_qac,
                "skip_pp": skip_pp,
                "skip_speaker_id": skip_speaker_id,
                "requested_payload": requested_payload,
                "remote_channels": remote_channels,
                "speaker_per_channel": speaker_per_channel_list
            }
        }

        channel.basic_publish(
            exchange="",
            routing_key="asr-inference-queue",
            body=json.dumps(job_payload),
            properties=pika.BasicProperties(
                delivery_mode=2,
                content_type="application/json"
            )
        )
        connection.close()

        log.info(f"Job published to asr-inference-queue for task_id = {recorded_task.task_id}")
        log.info(f"Job payload: {json.dumps(job_payload)}")

    except Exception as e:
        log.error(f"Failed to publish job to asr-inference-queue: {str(e)}")
        return TaskRecordService.prepare_error_return_model(
            session,
            response_error_message="Failed to queue the transcription job. Please try again.",
            error_codes=[ErrorCodesEnum.ERR_TASK_RECORD_ERROR]
        )

    # ── Close DB and return task_id to user ───────────────────────────
    session.close()
    log.info(f"Submit complete. task_id = {recorded_task.task_id}")

    if len(warnings) == 0:
        warnings = "no warnings"

    return ReturnModel[str].success(
    job_payload        
    )

@api_app.post("/submit_uri")
async def create_task(skip_qac: bool = False, skip_pp: bool = False, skip_speaker_id: bool = False, requested_payload: int = 0, optional_utility_token: Optional[str] = Form(""), signed_uri: Optional[str] = Form(""), token: str = Depends(JWTBearer()), session: Session = Depends(get_session)) -> ReturnModel[str]:
    token_information = AuthService.decode_token(token)
    if not token_information:
        return TaskRecordService.prepare_error_return_model(session, response_error_message="An invalid token was provided to the /submit_uri API.", error_codes=[ErrorCodesEnum.ERR_TOKEN_ERROR])

    log.info(f"""Received /submit_uri call from {token_information["user_name"]}
                    with signed_uri = {signed_uri},
                    with the following settings:
                    skip_qac = {skip_qac},
                    skip_pp = {skip_pp},
                    skip_speaker_id = {skip_speaker_id},
                    optional_utility_token = {optional_utility_token},
                    requested_payload = {requested_payload}"""
             )

    if requested_payload in [PayloadTypesEnum.Payload_CaseTestify.value]:
        if not optional_utility_token:
            log.error(
                f"If using requested_payload {PayloadTypesEnum.Payload_CaseTestify.value}, optional_utility_token cannot be empty.")
            return TaskRecordService.prepare_error_return_model(session,
                                                                response_error_message="Invalid input parameter configuration",
                                                                error_codes=[ErrorCodesEnum.ERR_INPUT_PARAMETER_ERROR]
                                                                )
        if optional_utility_token != OPTIONAL_UTILITY_TOKEN:
            log.error(
                f"If using requested_payload {PayloadTypesEnum.Payload_CaseTestify.value}, optional_utility_token must be correct.")
            return TaskRecordService.prepare_error_return_model(session,
                                                                response_error_message="Invalid input parameter configuration",
                                                                error_codes=[ErrorCodesEnum.ERR_INPUT_PARAMETER_ERROR]
                                                                )
    else:
        log.error(
            f"Unsupported requested_payload = {requested_payload}. Must be {PayloadTypesEnum.Payload_CaseTestify.value}")
        return TaskRecordService.prepare_error_return_model(session,
                                                            response_error_message="Invalid input parameter configuration",
                                                            error_codes=[ErrorCodesEnum.ERR_INPUT_PARAMETER_ERROR]
                                                            )

    warnings = []

    filename, temporary_file, error_codes = CaseTestifyRequestService.download_file_from_signed_uri(signed_uri)

    if error_codes:
        return TaskRecordService.prepare_error_return_model(session, response_error_message="ZIP file could not be downloaded.", error_codes=error_codes)

    # make a task record with the information we have so far
    recorded_task = DbService.create_task_record(
        session, token_information, filename, skip_qac, skip_pp, skip_speaker_id, '', requested_payload)
    if not recorded_task:
        return TaskRecordService.prepare_error_return_model(session, response_error_message="An error was encountered while creating a new task in our database, please try again in a few minutes.", error_codes=[ErrorCodesEnum.ERR_TASK_RECORD_ERROR])

    filedata = temporary_file.file.read()
    files_info = FileService.store_audio_files(filedata, filename, FileFormatCaseTestifyZip)
    Path(temporary_file.name).unlink(missing_ok=True)
    for rec in files_info:
        if rec.file_errors:
            return TaskRecordService.prepare_error_return_model(session, response_error_message="Errors detected while processing files to create the task.", error_codes=rec.file_errors)

    successful_files = DbService.add_files_to_db(
        session, recorded_task.task_id, recorded_task.creation_time, files_info)
    if successful_files is None:
        DbService.update_is_upload_acceptable(session, recorded_task.task_id, False)
        return TaskRecordService.prepare_error_return_model(session, response_error_message="An error was encountered while storing information in the database about the incoming file.", error_codes=[ErrorCodesEnum.ERR_INPUT_FILE_ERROR])

    entire_upload_was_acceptable = len(files_info) == len(successful_files)
    DbService.update_is_upload_acceptable(session, recorded_task.task_id, entire_upload_was_acceptable)
    if len(successful_files) == 0:
        return TaskRecordService.prepare_error_return_model(session, response_error_message="Invalid file(s) submitted.", error_codes=[ErrorCodesEnum.ERR_INPUT_FILE_ERROR])

    # Use Celery to put the task_id into the RabbitMQ queue
    perform_transcription_task.apply_async(args=[recorded_task.task_id], task_id=recorded_task.task_id)
    log.info(f'The following task was put in the RabbitMQ queue: {recorded_task.task_id}')

    # We're done now, close the DB session, and send the task_id back as the API response
    session.close()
    log.info("Closed the database connection")
    log.info(f'Submit call has now been processed, returning the following task_id: {recorded_task.task_id}')

    if len(warnings) == 0:
        warnings = "no warnings"

    return ReturnModel[str].success({"task_id": recorded_task.task_id, "warnings": warnings})

# @api_app.get("/status_apex")


async def get_apex_info(task_id: str, token: str = Depends(JWTBearer()), session: Session = Depends(get_session)) -> ReturnModel[List[dict]]:
    token_information = AuthService.decode_token(token)
    if not token_information:
        return TaskRecordService.prepare_error_return_model(session, response_error_message="An invalid token was presented to the /apex_info API.", error_codes=[ErrorCodesEnum.ERR_TOKEN_ERROR])

    username = token_information["user_name"]
    log.info(f"Received /status_apex request from user_name = {username} on task_id = {task_id}")
    try:
        task_record = DbService.get_task_record_by_task_id(session, task_id)
        if not task_record:
            return TaskRecordService.prepare_error_return_model(session, response_error_message='Unable to find task record', error_codes=[ErrorCodesEnum.ERR_TASK_RECORD_ERROR])

        customer_id = task_record.customer_id
        if customer_id != username:
            return TaskRecordService.prepare_error_return_model(session, response_error_message='Unauthorized access to task_record', error_codes=[ErrorCodesEnum.ERR_UNAUTHORIZED_TASK_ACCESS])

        log.info(f"Confirmed that provided username of {username} matches with username for task_id = {task_id}")

        apex_info = TaskRecordService.get_apex_info_for_task(session, task_id)
        log.info("Closing database connection")
        session.close()
        return ReturnModel[dict].success(apex_info)
    except Exception as e:
        log.error(str(e))
        return TaskRecordService.prepare_error_return_model(session, response_error_message="An unexpected error was encountered when getting the Apex information of the specified task.", error_codes=[ErrorCodesEnum.ERR_TASK_RECORD_ERROR])


@api_app.get("/status")
async def check_status(task_id: str, token: str = Depends(JWTBearer()), session: Session = Depends(get_session)) -> ReturnModel[List[dict]]:
    token_information = AuthService.decode_token(token)
    if not token_information:
        return TaskRecordService.prepare_error_return_model(session, response_error_message="An invalid token was presented to the /status API.", error_codes=[ErrorCodesEnum.ERR_TOKEN_ERROR])

    username = token_information["user_name"]
    log.info(f"Received /status request from user_name = {username} on task_id = {task_id}")
    try:
        task_record = DbService.get_task_record_by_task_id(session, task_id)
        if not task_record:
            return TaskRecordService.prepare_error_return_model(session, response_error_message='Unable to find task record', error_codes=[ErrorCodesEnum.ERR_TASK_RECORD_ERROR])
    except Exception as e:
        log.error(str(e))
        return TaskRecordService.prepare_error_return_model(session, response_error_message=f"An unexpected error was encountered when getting Task Record for task_id={task_id}", error_codes=[ErrorCodesEnum.ERR_TASK_RECORD_ERROR])

    customer_id = task_record.customer_id
    if customer_id != username:
        return TaskRecordService.prepare_error_return_model(session, response_error_message='Unauthorized access to task_record', error_codes=[ErrorCodesEnum.ERR_UNAUTHORIZED_TASK_ACCESS])
    log.info(f"Confirmed that provided username of {username} matches with username for task_id = {task_id}")

    try:
        file_statuses = TaskRecordService.get_file_statuses_for_task(session, task_id)
        if not file_statuses:
            return TaskRecordService.prepare_error_return_model(session, response_error_message="No file status information was found for the specified task", error_codes=[ErrorCodesEnum.ERR_TASK_RECORD_ERROR])
    except Exception as e:
        log.error(str(e))
        return TaskRecordService.prepare_error_return_model(session, response_error_message=f"An unexpected error was encountered when getting file statuses for task_id={task_id}", error_codes=[ErrorCodesEnum.ERR_TASK_RECORD_ERROR])

    try:
        task_status = TaskRecordService.get_task_status(task_record, file_statuses)
    except Exception as e:
        log.error(str(e))
        return TaskRecordService.prepare_error_return_model(session, response_error_message=f"An unexpected error was encountered when getting status for task_id={task_id}", error_codes=[ErrorCodesEnum.ERR_TASK_RECORD_ERROR])
    try:
        error_data = TRXErrorService.get_aggregate_input_errors_for_task_id(session, task_record.task_id)
    except Exception as e:
        log.error(str(e))
        return TaskRecordService.prepare_error_return_model(session, response_error_message=f"An unexpected error was encountered when getting error data for task_id={task_id}", error_codes=[ErrorCodesEnum.ERR_TASK_RECORD_ERROR])

    log.info(f"/status API response now set to the following")
    log.info(json.dumps(task_status))
    log.info(json.dumps(file_statuses))
    log.info("Closing database connection")
    session.close()
    if task_record.requested_payload in [
        PayloadTypesEnum.Payload_TRX_OriginalAudioPlaintextEncryptedJson.value,
        PayloadTypesEnum.Payload_TRX_SgmcaAudioNoPlaintextEncryptedJson.value,
        PayloadTypesEnum.Payload_TRX_SgmcaAudioPlaintextEncryptedJson.value
    ]:
        return StatusModelTRX.success(task_status, file_statuses, error_data, "")
    else:
        return StatusModel.success(task_status, file_statuses, "")


@api_app.get("/download")
async def download_transcriptions(task_id: str, token: str = Depends(JWTBearer()), session: Session = Depends(get_session)) -> FileResponse:
    token_information = AuthService.decode_token(token)
    if not token_information:
        return TaskRecordService.prepare_error_return_model(session, response_error_message="An invalid token was presented to the /download API.", error_codes=[ErrorCodesEnum.ERR_TOKEN_ERROR])

    username = token_information["user_name"]
    log.info(f"Received /download API request from user_name = {username} on task_id = {task_id}")

    try:
        task_record = TaskRecordService.get_task(session, task_id)
        if not task_record:
            return TaskRecordService.prepare_error_return_model(session, response_error_message='Unable to find task record in the database', error_codes=[ErrorCodesEnum.ERR_TASK_RECORD_ERROR])

        username = token_information["user_name"]
        customer_id = task_record.customer_id
        if customer_id != username:
            return TaskRecordService.prepare_error_return_model(session, response_error_message='Unauthorized access to task_record', error_codes=[ErrorCodesEnum.ERR_UNAUTHORIZED_TASK_ACCESS])

        log.info(f"Confirmed that provided username of {username} matches with username for task_id = {task_id}")

        file_statuses = TaskRecordService.get_file_statuses_for_task(session, task_id)
        if not file_statuses:
            return TaskRecordService.prepare_error_return_model(session, response_error_message=f"Could not obtain file statuses for task_id = {task_id}", error_codes=[ErrorCodesEnum.ERR_TASK_RECORD_ERROR])

        task_status = TaskRecordService.get_task_status(task_record, file_statuses)
        error_data = TRXErrorService.get_aggregate_input_errors_for_task_id(session, task_record.task_id)
        if not task_status["task_ready_for_download"]:
            external_message = "Task is not available for download."
            log.info(external_message)
            log.info(json.dumps(task_status))
            log.info(json.dumps(file_statuses))
            log.info("Closing database connection")
            session.close()
            return StatusModel.error(external_message)

        TaskRecordService.update_relevant_file_download_timestamps_for_task(
            session, task_id, datetime.now(timezone.utc))

        requested_payload = task_record.requested_payload

        file_locations = TaskRecordService.get_output_file_locations_for_task(session, task_id)
        if not file_locations:
            return TaskRecordService.prepare_error_return_model(session, response_error_message=f"No files were found for the provided task_id = {task_id}", error_codes=[ErrorCodesEnum.ERR_TASK_RECORD_ERROR])

        original_upload_file_name = str(task_record.original_upload_file_name)
        download_filename_without_extension, download_filename_extension = os.path.splitext(original_upload_file_name)
        log.info(f"Now preparing download file for task_id = {task_id} using payload type = {requested_payload}")

        upload_file_with_type = FileFormatType(original_upload_file_name).get_file_type()

        if requested_payload in [
            PayloadTypesEnum.Payload_OriginalAudioPlaintextEncryptedJson.value,
            PayloadTypesEnum.Payload_TRX_OriginalAudioPlaintextEncryptedJson.value
        ]:
            media_type = 'application/zip'
            download_filename = f"{download_filename_without_extension}.zip"
            output_file_location = FileService.prepare_zip_payload(
                task_id, file_locations, include_plaintext=True, include_unencrypted_json=False,
                include_encrypted_json=True, include_crc=True, include_original_audio=True,
                include_converted_audio=False
            )
        elif requested_payload in [PayloadTypesEnum.Payload_CaseTestify.value]:
            media_type = 'application/zip'
            download_filename = f"{download_filename_without_extension}.zip"
            output_file_location = FileService.prepare_zip_payload(
                task_id, file_locations, include_plaintext=True, include_unencrypted_json=False,
                include_encrypted_json=True, include_crc=True, include_original_audio=False,
                include_converted_audio=False
            )
        elif requested_payload in [PayloadTypesEnum.Payload_NoAudioNoPlaintextUnencryptedJson.value]:
            if len(file_locations) == 1:
                # just send out a single unencrypted json file
                media_type = 'application/json'
                download_filename = f"{download_filename_without_extension}.json"
                output_file_location = FileService.stage_local_copy_of_file(file_locations[0]["json_file_location"])
            else:
                media_type = 'application/zip'
                download_filename = f"{download_filename_without_extension}.zip"
                output_file_location = FileService.prepare_zip_payload(
                    task_id, file_locations, include_plaintext=False, include_unencrypted_json=True,
                    include_encrypted_json=False, include_crc=False, include_original_audio=False,
                    include_converted_audio=False
                )
        elif requested_payload in [PayloadTypesEnum.Payload_NoAudioPlaintextEncryptedJson.value]:
            media_type = 'application/zip'
            download_filename = f"{download_filename_without_extension}.zip"
            output_file_location = FileService.prepare_zip_payload(
                task_id, file_locations, include_plaintext=True, include_unencrypted_json=False,
                include_encrypted_json=True, include_crc=True, include_original_audio=False,
                include_converted_audio=False
            )
        elif requested_payload in [PayloadTypesEnum.Payload_TRX_SgmcaAudioNoPlaintextEncryptedJson.value]:
            media_type = 'application/zip'
            download_filename = f"{download_filename_without_extension}.zip"
            output_file_location = FileService.prepare_zip_payload(
                task_id, file_locations, include_plaintext=False, include_unencrypted_json=False,
                include_encrypted_json=True, include_crc=True, include_original_audio=False,
                include_converted_audio=True
            )
        elif requested_payload in [PayloadTypesEnum.Payload_TRX_SgmcaAudioPlaintextEncryptedJson.value]:
            media_type = 'application/zip'
            download_filename = f"{download_filename_without_extension}.zip"
            output_file_location = FileService.prepare_zip_payload(
                task_id, file_locations, include_plaintext=True, include_unencrypted_json=False,
                include_encrypted_json=True, include_crc=True, include_original_audio=False,
                include_converted_audio=True
            )
        elif requested_payload == PayloadTypesEnum.Payload_AudioPlainTextWithAndWithOutDiarizationEncrypted.value:
            # Assuming all audio files in file_locations are of the same type
            if Path(file_locations[0]["original_audio_file_name"]).suffix == ".sgmca":
                include_original_audio = False
                include_converted_audio = True
                include_audio_chunk_segments = True
            else:
                include_original_audio = True
                include_converted_audio = False
                include_audio_chunk_segments = False
            media_type = 'application/zip'
            download_filename = f"{download_filename_without_extension}.zip"
            output_file_location = FileService.prepare_zip_payload(
                task_id, file_locations, include_plaintext=True, include_unencrypted_json=False,
                include_encrypted_json=True, include_crc=True, include_original_audio=include_original_audio,
                include_converted_audio=include_converted_audio, include_plaintext_no_diarization=True,
                include_encrypted_json_no_diarization=True, include_crc_no_diarization=True,
                include_audio_chunk_segments=include_audio_chunk_segments,
            )
        else:
            all_payload_values = [payload.value for payload in PayloadTypesEnum]
            return TaskRecordService.prepare_error_return_model(
                session, response_error_message="Invalid input parameters, check documentation.",
                log_error_message=f"""Unsupported requested_payload type. Must be one of the following numbers: 
                    {all_payload_values}""",
                error_codes=[ErrorCodesEnum.ERR_INPUT_PARAMETER_ERROR]
            )
        log.info(f"The following download file has been prepared on local disk: {output_file_location}")
        log.info("Closing database connection")
        session.close()
        log.info(f"Returning File as API response with filename = {download_filename}")
        return FileResponse(
            path=output_file_location, media_type=media_type, filename=download_filename,
            background=BackgroundTask(FileService.delete_local_file, output_file_location)
        )
    except Exception as e:
        log.error(str(e))
        return TaskRecordService.prepare_error_return_model(
            session,
            response_error_message="An unexpected error was encountered when checking and preparing the download.",
            error_codes=[ErrorCodesEnum.ERR_UNEXPECTED_DOWNLOAD_ERROR]
        )

if __name__ == '__main__':
    uvicorn.run('api:api_app', host="0.0.0.0", port=8000, log_level="debug")
