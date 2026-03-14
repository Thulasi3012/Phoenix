from sqlalchemy.orm import Session
from config.config import AppConfig
from log.logger import getAppLogger
from services.db_service import DbService, get_celery_db_session
from services.file_service import FileService
from services.encryption_service import EncryptionService
from services.conversion_service import ConversionService
from models.constants.file_format_types import FileFormatType, FileFormatSgmca, FileFormatOpus
from models.constants.file_status import FileStatusEnum, TRXFileStatusEnum
from models.db.records import TaskRecord, FileRecord, TRXFileRecord
from models.constants.payload_types import PayloadTypesEnum
from services.apex_service import ApexService
from typing import List
import json
import requests
import re
from datetime import datetime, timezone
import binascii
import os
from pathlib import Path
import uuid
import time
import functools
import pika
from services.common_utils import exception_message_gen, compose_ph_config

config = AppConfig.get_config()
log = getAppLogger()
BATCHMODE_CONNECT_TIMEOUT_IN_SECONDS = 3600  # 60 minute timeout connect to BatchMode
BATCHMODE_READ_TIMEOUT_IN_SECONDS = 12600  # 3.5 hours max time to receive any data from BatchMode
BATCHMODE_RETRY_EVERY_N_SECONDS = 2
BATCHMODE_TIMEOUT_FOR_BUSY_IN_SECONDS = 7200


def retry_post(wait_time):
    # Will wait "wait_time" seconds before retrying post method
    max_retries = int(BATCHMODE_TIMEOUT_FOR_BUSY_IN_SECONDS/wait_time)

    def real_decorator(function):
        @functools.wraps(function)
        def wrapper(*args, **kwargs):
            retries = 0
            response = None
            while retries < max_retries:
                try:
                    response = function(*args)
                    if response.status_code == 102:
                        log.info(f"Phoenix is busy. Retrying {retries}/{max_retries} times")
                        time.sleep(BATCHMODE_RETRY_EVERY_N_SECONDS)
                        retries += 1
                    elif response.status_code == 200:
                        break
                except Exception as e:
                    raise e
            return response
        return wrapper
    return real_decorator


def delete_file_from_azure(file_system, file_path: str):
    try:
        file_system.rm(file_path)
        log.info(f"Removed {file_path} from Azure (it's invisible to cleanup_service)")
    except Exception as e:
        log.error(exception_message_gen(e, f"Failed to remove file {file_path} from Azure."))


def remove_local_file(file_path: str):
    try:
        Path(file_path).unlink(missing_ok=True)
        log.info(f"-- Deleted {file_path}")
    except Exception as e:
        log.error(exception_message_gen(e, f"Failed to delete temporary file {file_path}"))


class TranscriptionService:

    @staticmethod
    @retry_post(BATCHMODE_RETRY_EVERY_N_SECONDS)
    def post_method(filetype, url, auth, ph_config, local_audio_file_path):
        return requests.post(
            url=url, auth=auth,
            files={
                filetype: open(local_audio_file_path, 'rb'),
                'config': (None, json.dumps(ph_config), 'application/json')
            },
            timeout=(BATCHMODE_CONNECT_TIMEOUT_IN_SECONDS, BATCHMODE_READ_TIMEOUT_IN_SECONDS)
        )

    @classmethod
    def process_transcription_task(self, task_id: str):
        NUMBER_OF_DATABASE_RETRIES = 3
        log.info(f'Now processing the task with the following task_id: {task_id}')
        log.info("Acquiring Database session")
        session = get_celery_db_session()
        log.info("Database session acquired")

        # Process TRX Files, if found
        # Note: we don't know if there are any TRX files until we check the db table for TRX files
        trx_file_records = []
        open_format_files_with_inputs = []
        output_files_with_sgmca_locations_and_inputs = []
        log.info(f"Checking whether there are TRX files associated with task_id = {task_id}")

        for attempt_index in range(0, NUMBER_OF_DATABASE_RETRIES):
            try:
                trx_file_records: List[TRXFileRecord] = DbService.get_file_records_for_task_id(
                    session, task_id, TRXFileRecord)
                # if this succeeds, no need to retry attempts
                break
            except Exception as e:
                # if we are not at the last attempt, record the current retry in the logs
                if attempt_index < (NUMBER_OF_DATABASE_RETRIES - 1):
                    log.error(exception_message_gen(
                        e, f"We experienced the following error getting TRX file records for task_id={task_id}"))
                    log.info(f"Retrying attempt to contact database to get TRX file records for task_id={task_id}")
                else:
                    # if this is the last attempt, we give up and report a final error into the logs, and terminate this procedure
                    log.error(exception_message_gen(
                        e, f"Error getting TRX file records (tried 3 times) for task_id={task_id}"))
                    log.error("Closing database session")
                    session.close()
                    return

        if trx_file_records:
            log.info(f"TRX FILES FOUND for task_id={task_id}")

        task_record = None

        for attempt_index in range(0, NUMBER_OF_DATABASE_RETRIES):
            try:
                log.info(f"Fetching task from the database with task_id = {task_id}")
                task_record: TaskRecord = DbService.get_task_record_by_task_id(session, task_id)
                if task_record:
                    log.info(f"""Found the following task from the database
                                task_id = {task_record.task_id},
                                customer_id = {task_record.customer_id},
                                apex_job_order_id = {task_record.apex_job_order_id},
                                apex_audio_guid = {task_record.apex_audio_guid},
                                apex_job_id = {task_record.apex_job_id},
                                apex_job_name = {task_record.apex_job_name},
                                apex_token = {task_record.apex_token},
                                is_upload_acceptable = {task_record.is_upload_acceptable},
                                creation_time = {task_record.creation_time},
                                skip_qac = {task_record.skip_qac},
                                skip_pp = {task_record.skip_pp},
                                skip_speaker_id = {task_record.skip_speaker_id},
                                remote_channels = {task_record.remote_channels},
                                speaker_per_channel_list = {task_record.speaker_per_channel},
                                requested_payload = {task_record.requested_payload},
                                scheduled_task_interval_start_time = {task_record.scheduled_task_interval_start_time},
                                scheduled_task_interval_end_time = {task_record.scheduled_task_interval_end_time},
                                notes = {task_record.notes}""")
                    # database interaction was successful, no more retries
                    break
                else:
                    log.error(f"Task with task_id = {task_id} could not be found in the database")
                    session.close()
                    return
            except Exception as e:
                if attempt_index < (NUMBER_OF_DATABASE_RETRIES - 1):
                    log.error(exception_message_gen(
                        e, f"An error occurred in obtained the task record for task_id={task_id}"))
                else:
                    log.error(exception_message_gen(
                        e, f"Exception occurred while trying to get the task record for task_id={task_id} and all retries have failed"))
                    log.error("Closing database session")
                    session.close()
                    return

        log.info("Task has been fetched from the database")
        track_billing_in_apex = ApexService.should_track_billing_in_apex(task_record.requested_payload)
        log.info(f"Apex Billing active for this procedure? {track_billing_in_apex}")

        if trx_file_records:
            for trx_file_record in trx_file_records:
                log.info(f"Found unconverted TRX files for task_id = {task_id}. Converting them before transcription.")

                log.info(f'Fetched {len(trx_file_records)} TRX file records for this task from the database')
                log.info(f'Begin converting TRX files to open format files')
                try:
                    open_format_files_with_inputs = ConversionService.convert_trx2openformat(trx_file_record)
                except Exception as e:
                    log.error(exception_message_gen(e, "Error while processing TRX files."))
                    log.warning("Some files may have been processed correctly. Continuing transcription process.")

                if not open_format_files_with_inputs:
                    log.error(f"No open format files generated while processing TRX files. Nothing will be transcribed.")
                    DbService.update_file_status(session, trx_file_record.file_id,
                                                 TRXFileStatusEnum.File_Conversion_Failure.value, TRXFileRecord)
                    log.error("EXITING NOW")
                    return

                creation_time = datetime.now(timezone.utc)
                for open_format_file_with_type, input_files_for_open_format in open_format_files_with_inputs.items():
                    open_format_file_with_type.store_audio_file()
                    trx_files_with_type = []
                    for input_file in input_files_for_open_format:
                        input_file_with_type = FileFormatType(input_file).get_file_type()
                        input_file_with_type.file_record.open_format_file_name = open_format_file_with_type.file_name
                        trx_files_with_type.append(input_file_with_type)
                    open_format_files_with_inputs[open_format_file_with_type] = trx_files_with_type

                successful_files = DbService.add_files_to_db(
                    session, task_id, creation_time, list(open_format_files_with_inputs))

                log.info(
                    f"Now updating status of TRX input file with file_id = {trx_file_record.file_id} to File_Conversion_In_Progress")
                DbService.update_file_status(session, trx_file_record.file_id,
                                             TRXFileStatusEnum.File_Conversion_In_Progress.value, TRXFileRecord)

                output_files_with_sgmca_location = ConversionService.convert_trx_m4a2sgmca(
                    open_format_files_with_inputs)

                log.info(
                    f"Now updating status of TRX input file with file_id = {trx_file_record.file_id} to File_Conversion_Success")
                DbService.update_file_status(session, trx_file_record.file_id,
                                             TRXFileStatusEnum.File_Conversion_Success.value, TRXFileRecord)

                output_files_with_sgmca_locations_and_inputs = {}
                sgmca_file_list = []
                processed_sgmca = {}

                for output_file in output_files_with_sgmca_location:            # output_file = m4a
                    # output_file.file_info__converted_output_audio_file_location = sgmca_title
                    if not output_file.file_info__converted_output_audio_file_location in processed_sgmca:
                        sgmca_file_obj = FileFormatType(
                            output_file.file_info__converted_output_audio_file_location).get_file_type()
                        sgmca_file_obj.path_to_temporary_file = os.path.abspath(
                            output_file.file_info__converted_output_audio_file_location)
                        sgmca_file_obj.store_audio_file()
                        processed_sgmca.update(
                            {output_file.file_info__converted_output_audio_file_location: sgmca_file_obj})
                        try:
                            Path(sgmca_file_obj.path_to_temporary_file).unlink(missing_ok=True)
                            log.info(f"-- Deleted {sgmca_file_obj.path_to_temporary_file}")
                        except Exception as e:
                            log.error(exception_message_gen(
                                e, f"Failed to delete temporary file {sgmca_file_obj.path_to_temporary_file}"))
                        sgmca_file_obj.file_record.input_file_original_number_of_channels = output_file.file_info__original_number_of_channels
                        sgmca_file_list.append(sgmca_file_obj)
                    else:
                        sgmca_file_obj = processed_sgmca[output_file.file_info__converted_output_audio_file_location]

                    sgmca_file_obj.file_info__length = float(
                        sgmca_file_obj.file_info__length) + float(output_file.file_info__length)
                    sgmca_file_obj.file_record.input_file_length = sgmca_file_obj.file_info__length

                    trx_file_inputs = open_format_files_with_inputs[output_file]
                    output_file.file_info__converted_output_audio_file_location = sgmca_file_obj.file_info__output_audio_file_location
                    output_file.file_record.output_file_uri_audio_converted = sgmca_file_obj.file_info__output_audio_file_location

                    output_files_with_sgmca_locations_and_inputs.update({output_file: trx_file_inputs})

                successful_files_sgmca = DbService.add_files_to_db(session, task_id, creation_time, sgmca_file_list)

                for sgmca_file in successful_files_sgmca:
                    log.info(
                        f"Now updating to Sgmca_Audio_Created status for File record with file_id = {sgmca_file.file_record.file_id}")
                    if DbService.update_file_status(session, sgmca_file.file_record.file_id, FileStatusEnum.Sgmca_Audio_Created.value):
                        log.info("Successfully updated File record status to Sgmca_Audio_Created")
                    else:
                        log.error("An error occurred while updating the File record's status to Sgmca_Audio_Created")

                for open_format_file in output_files_with_sgmca_locations_and_inputs:
                    input_file_list = output_files_with_sgmca_locations_and_inputs[open_format_file]
                    file_relationship_info = {}
                    sgmca_file_record = DbService.get_file_record_for_output_path(
                        session, open_format_file.file_record.output_file_uri_audio_converted)
                    for input_file_with_info in input_file_list:
                        file_relationship_info = {"task_id": task_id,
                                                  "trx_zip_file_name": trx_file_record.input_file_original_name,
                                                  "trx_zip_file_id": trx_file_record.file_id,
                                                  "open_format_file_name": open_format_file.file_record.input_file_original_name,
                                                  "open_format_file_id": open_format_file.file_record.file_id,
                                                  "sgmca_format_file_name": sgmca_file_record.input_file_original_name,
                                                  "sgmca_format_file_id": sgmca_file_record.file_id,
                                                  "input_file_name": input_file_with_info.file_name,
                                                  "unique_id": str(uuid.uuid4())}
                        DbService.add_single_file_to_relationship_record(session, task_id, file_relationship_info)
        file_records = None

        for attempt_index in range(0, NUMBER_OF_DATABASE_RETRIES):
            try:
                log.info(f"Fetching file records from the database for the task with task_id = {task_id}")
                file_records: List[FileRecord] = DbService.get_file_records_for_task_id(session, task_id)
                if file_records:
                    log.info(f'Fetched {len(file_records)} file records for this task from the database')
                    # No need for database retries
                    break
                else:
                    error_message = "Unable to get files for task"
                    log.error(error_message)
                    session.close()
                    return
            except Exception as e:
                if attempt_index < (NUMBER_OF_DATABASE_RETRIES - 1):
                    log.error(exception_message_gen(
                        e, f"An exception occurred looking up the files for task with task_id={task_id}"))
                    log.info(f"Now retrying getting files for task with task_id={task_id}")
                else:
                    error_message = "Exception occurred while trying to get files for task, even after three retries"
                    log.error(exception_message_gen(
                        e, f"Exception occurred while trying to get files for task with task_id={task_id}, even after {NUMBER_OF_DATABASE_RETRIES} retries"))
                    session.close()
                    return

        successfully_transcribed_files = []
        if trx_file_records:
            for trx_file_record in trx_file_records:
                log.info(
                    f"Updating status for TRX file with file_id = {trx_file_record.file_id} to Transcription_In_Progress")
                DbService.update_file_status(session, trx_file_record.file_id,
                                             TRXFileStatusEnum.Transcription_In_Progress.value, TRXFileRecord)
        for file_record in file_records:
            if file_record.input_file_deleted:
                continue
            is_paylod_type_with_and_without_diarization = task_record.requested_payload == PayloadTypesEnum.Payload_AudioPlainTextWithAndWithOutDiarizationEncrypted.value
            file_with_type = FileFormatType(file_record.input_file_original_name).get_file_type(
                is_paylod_type_with_and_without_diarization=is_paylod_type_with_and_without_diarization)
            if isinstance(file_with_type, FileFormatSgmca) and trx_file_records:
                log.info(
                    f"Now updating to Transcription_In_Progress status for File record with file_id = {file_record.file_id}")
                if DbService.update_file_status(session, file_record.file_id, FileStatusEnum.Transcription_In_Progress.value):
                    log.info("Successfully updated File record status to Transcription_In_Progress")
                else:
                    log.error("An error occurred while updating the File record's status to Transcription_In_Progress")
                continue
            log.info(f"""We will now look into transcribing the file with the following File record:
                        file_id = {file_record.file_id},
                        task_id = {file_record.task_id},
                        apex_job_file_id = {file_record.apex_job_file_id},
                        upload_time = {file_record.upload_time},
                        input_file_original_name = {file_record.input_file_original_name},
                        input_file_uri = {file_record.input_file_uri},
                        input_file_length = {file_record.input_file_length},
                        input_file_fingerprint_md5 = {file_record.input_file_fingerprint_md5},
                        input_file_fingerprint_sha1 = {file_record.input_file_fingerprint_sha1},
                        input_file_original_number_of_channels = {file_record.input_file_original_number_of_channels},
                        input_file_original_sample_rate = {file_record.input_file_original_sample_rate},
                        input_file_original_bit_rate = {file_record.input_file_original_bit_rate},
                        input_file_original_encoding = {file_record.input_file_original_encoding},
                        input_file_size = {file_record.input_file_size},
                        input_file_to_transcribe_uri = {file_record.input_file_to_transcribe_uri},
                        output_file_uri_audio = {file_record.output_file_uri_audio},
                        output_file_uri_audio_converted = {file_record.output_file_uri_audio_converted},
                        output_file_uri_plaintext = {file_record.output_file_uri_plaintext},
                        output_file_uri_json = {file_record.output_file_uri_json},
                        output_file_uri_json_encrypted ={file_record.output_file_uri_json_encrypted},
                        output_file_uri_crc = {file_record.output_file_uri_crc},
                        output_file_size_plaintext = {file_record.output_file_size_plaintext},
                        output_file_size_json = {file_record.output_file_size_json},
                        output_file_size_json_encrypted = {file_record.output_file_size_json_encrypted},
                        output_file_size_crc = {file_record.output_file_size_crc},
                        number_of_words_in_transcription = {file_record.number_of_words_in_transcription},
                        output_file_download_timestamp = {file_record.output_file_download_timestamp},
                        current_status = {file_record.current_status},
                        notes = {file_record.notes}
                        """)

            if file_record.current_status in [FileStatusEnum.Rejected.value, FileStatusEnum.Storage_Failure.value]:
                log.warning(
                    f"This file was marked as {file_record.current_status}, so we will skip trying to transcribe it")
                continue

            if not file_record.input_file_to_transcribe_uri:
                log.warning(
                    f"This file has no input_file_to_transcribe_uri, so we will skip trying to transcribe it. Marking it as Rejected.")
                DbService.update_file_status(session, file_record.file_id, FileStatusEnum.Rejected.value)
                continue

            log.info(
                f"Attempting to mark the status of File with file_id = {file_record.file_id} as Transcription_In_Progress in the database")

            if DbService.update_file_status(session, file_record.file_id, FileStatusEnum.Transcription_In_Progress.value):
                log.info(
                    f'File status for file {file_record.file_id} updated as Transcription_In_Progress in the database')
            else:
                log.error(f"Failed to update File record in the database")

            log.info(f"Now attempting to transcribe the file with file_id = {file_record.file_id}")
            updated_file_record = TranscriptionService.transcribe_file_using_phoenix(session, file_record)
            if updated_file_record:
                log.info(
                    "Transcription was successful, now updating File record with information about transcription output file outputs")
                if DbService.update_output_file_details(session, updated_file_record):
                    log.info("Transcription output file information now saved into database")
                    file_with_type.populate_file_attribute_info_from_record(updated_file_record)
                    file_with_type.file_record = updated_file_record
                    successfully_transcribed_files.append(file_with_type)
                    log.info("Transcription was successful, now updating file status information in the database")
                else:
                    error_message = "An error occurred while storing output file information into the database"
                    log.error(error_message)
                    log.info(f"Now marking the file record with file_id = {file_record.file_id} with an Error status")
                    DbService.update_file_status(session, file_record.file_id, FileStatusEnum.Error.value)
                    DbService.update_file_notes(session, file_record.file_id, error_message)

                log.info(
                    f"Now updating to Transcription_Completed status for File record with file_id = {updated_file_record.file_id}")
                if DbService.update_file_status(session, updated_file_record.file_id, FileStatusEnum.Transcription_Completed.value):
                    log.info("Successfully updated File record status to Transcription_Completed")
                else:
                    log.error("An error occurred while updating the File record's status to Transcription_Completed")
                    continue
            else:
                error_message = "Transcription failed"
                log.error(error_message)
                log.info("We will now mark the file record status as Error, in the database and in Apex")
                DbService.update_file_status(session, file_record.file_id, FileStatusEnum.Error.value)
                DbService.update_file_notes(session, file_record.file_id, error_message)
                if trx_file_records:
                    error_info = {"task_id": task_id,
                                  "input_file_original_name": file_record.input_file_original_name,
                                  "file_id": file_record.file_id,
                                  "error_code": "ERR_FAILED_TRANSCRIPTION",
                                  # we log the Morpheus error message in the db, but the message in "status" API call response comes from models.constants.error_codes
                                  "error_message": error_message,
                                  "zip_file_error": False,
                                  "input_file_error": True}
                    error_record = DbService.add_error_to_db(session, task_id, error_info)
        if track_billing_in_apex:
            if successfully_transcribed_files:
                log.info("Now storing billing information for this task into Apex, and cross-referencing Apex ids into our database")
                apex_submission_successful = ApexService.submit_job_info(
                    session, task_record, successfully_transcribed_files)
                if not apex_submission_successful:
                    log.error(
                        f"Failed to update Apex billing information for task_id = {task_record.task_id}. Check if there's an Apex issue.")
                    error_message = "Error in processing request; please resubmit the file."
                    log.error(error_message)
                    log.warning(
                        f"We will now mark File status as Error in the database for all files with task_id = {task_record.task_id}")
                    for successful_file in successfully_transcribed_files:
                        log.warning(f"... Marking file_id = {successful_file.file_record.file_id}")
                        DbService.update_file_status(
                            session, successful_file.file_record.file_id, FileStatusEnum.Error.value)
                        DbService.update_file_notes(session, successful_file.file_record.file_id, error_message)
                else:
                    log.info(
                        f"Successfully updated Apex billing information for task_id = {task_record.task_id}, apex_job_order_id = {task_record.apex_job_order_id}, apex_job_id = {task_record.apex_job_id}")
                    log.info(
                        f"Attempting to mark the File status as Processing in Apex for files with task_id = {task_record.task_id}, apex_job_order_id = {task_record.apex_job_order_id}, apex_job_id = {task_record.apex_job_id}")
                    for successful_file in successfully_transcribed_files:
                        # We're setting the file status to "processing" in Apex, then setting it to "complete" right away. It's not strictly necessary but preserves the expected order of status changes.
                        if ApexService.update_file_status_as_processing(task_record.apex_token, successful_file.file_record.apex_job_file_id, ""):
                            log.info(
                                f"Successfully updated file status in Apex for file with apex_job_file_id = {successful_file.file_record.apex_job_file_id}")
                        else:
                            log.error(
                                f"Failed to update file status in Apex for file with apex_job_file_id = {successful_file.file_record.apex_job_file_id}")
                        log.info(
                            f"Now attempting to update the status to Complete for Apex record for file with apex_job_file_id = {successful_file.file_record.apex_job_file_id}")
                        if ApexService.update_file_status_as_complete(
                                task_record.apex_token, successful_file.file_record.apex_job_file_id,
                                successful_file.file_record.output_file_uri_plaintext,
                                successful_file.file_record.output_file_uri_json_encrypted,
                                successful_file.file_record.output_file_uri_json,
                                ""):
                            log.info(
                                f"Successfully updated Apex file record status to Complete for file with apex_job_file_id = {successful_file.file_record.apex_job_file_id}")
                        else:
                            log.error(
                                f"An error occurred in updating the Apex file record status to Complete for file with apex_job_file_id = {successful_file.file_record.apex_job_file_id}")

                    log.info(
                        f"Updating Apex job status to Complete, for Apex job with apex_job_order_id = {task_record.apex_job_order_id}")
                    if ApexService.update_job_status_as_complete(task_record.apex_token, task_record.apex_job_order_id, ""):
                        log.info(
                            f"Successfully updated Apex Job status to Complete for Apex Job with apex_job_order_id = {task_record.apex_job_order_id}")
                    else:
                        log.error(
                            f"An error occurred while updating the Apex job status to Complete for Apex Job with apex_job_order_id = {task_record.apex_job_order_id}")
            else:
                log.error("No files have been successfully transcribed by Phoenix. Nothing will be recorded in Apex.")
                log.error("Closing database connection and exiting")
                session.close()
                return

        if trx_file_records:
            aggregate_transcripts = {}
            trx_file_statuses = {}
            for trx_file_record in trx_file_records:
                trx_file_statuses.update({trx_file_record: True})
            for file_record in file_records:
                if file_record.current_status in [FileStatusEnum.Transcription_In_Progress.value] and str(file_record.input_file_original_name).endswith(".sgmca"):
                    sgmca_component_open_files = DbService.get_related_file_record_ids_for_file_id(
                        session, file_record.file_id, "open", "sgmca")
                    sgmca_source_trxzip_file_id = DbService.get_related_file_record_ids_for_file_id(
                        session, file_record.file_id, "trx", "sgmca")[0][0]       # there's only one TRX zip file per SGMCA (and per task)
                    sgmca_source_trxzip_file_record = DbService.get_file_record_for_file_id(
                        session, sgmca_source_trxzip_file_id, TRXFileRecord)
                    # Doesn't mean that the SGMCA file has a successful transcription. This will be determined in the following code block.
                    transcription_success = True
                    for open_file in sgmca_component_open_files:
                        open_file_record = DbService.get_file_record_for_file_id(session, open_file[0])
                        if open_file_record.current_status not in [FileStatusEnum.Transcription_Completed.value]:
                            transcription_success = False
                            trx_file_statuses.update({sgmca_source_trxzip_file_record: False})
                            break       # just one component file failure renders the whole TRX zip status a failure

                        if open_file_record.file_concat_order is None or open_file_record.transcription_time_offset is None:
                            log.error(
                                f"Impossible to determine file order of components for .sgmca file. Resulting transcript and audio may not be correct.")
                            log.error(
                                f" This information is kept in 'files' db table. file order: 'file_concat_order', transcript timestamp offset: 'transcription_time_offset'.")
                            log.error(f'Exiting now.')
                            return
                        else:
                            order = int(open_file_record.file_concat_order)
                            offset = float(open_file_record.transcription_time_offset)

                        transcript_json = []
                        transcript_asrtext_list = []
                        transcript_file_uri = open_file_record.output_file_uri_json
                        transcript_local_copy = os.path.abspath(
                            FileService.stage_local_copy_of_file(transcript_file_uri))
                        with open(transcript_local_copy) as trans:
                            transcript_json = json.load(trans)
                        transcript_asrtext_list = TranscriptionService.update_time_offset(transcript_json, offset)

                        if not file_record.file_id in aggregate_transcripts:
                            none_list = [None] * len(sgmca_component_open_files)
                            aggregate_transcripts[file_record.file_id] = none_list
                            aggregate_transcripts[file_record.file_id][int(order)] = transcript_asrtext_list
                        else:
                            aggregate_transcripts[file_record.file_id][int(order)] = transcript_asrtext_list
                    if transcription_success:
                        log.info(
                            f"Now updating to Transcription_Completed status for SGMCA File record with file_id = {file_record.file_id}")
                        if DbService.update_file_status(session, file_record.file_id, FileStatusEnum.Transcription_Completed.value):
                            log.info("Successfully updated SGMCA File record status to Transcription_Completed")
                        else:
                            log.error("An error occurred while updating the SGMCA File record's status to Transcription_Completed")
                    else:
                        error_message = "SGMCA transcription failed due to one of the component file transcription failures"
                        log.error(error_message)
                        log.info(
                            f"We will now mark the file-record status as Error for SGMCA File record with file_id = {file_record.file_id}")
                        if DbService.update_file_status(session, file_record.file_id, FileStatusEnum.Error.value):
                            log.info("Successfully updated SGMCA File record status to Error")
                        else:
                            log.error("An error occurred while updating the SGMCA File record's status to Error")
                        DbService.update_file_notes(session, file_record.file_id, error_message)
                        error_info = {"task_id": task_id,
                                      "input_file_original_name": file_record.input_file_original_name,
                                      "file_id": file_record.file_id,
                                      "error_code": "ERR_SGMCA_COMPONENT_ERROR",
                                      # we log the Morpheus error message in the db, but the message in "status" API call response comes from models.constants.error_codes
                                      "error_message": error_message,
                                      "zip_file_error": False,
                                      "input_file_error": True}
                        error_record = DbService.add_error_to_db(session, task_id, error_info)

            for trx_file_record, trx_file_status in trx_file_statuses.items():
                if trx_file_status:
                    log.info(
                        f"Updating the status of TRX file with file_id = {trx_file_record.file_id} to Transcription_Completed")
                    DbService.update_file_status(session, trx_file_record.file_id,
                                                 TRXFileStatusEnum.Transcription_Completed.value, TRXFileRecord)
                else:
                    log.info(f"Updating the status of TRX file with file_id = {trx_file_record.file_id} to Error")
                    DbService.update_file_status(session, trx_file_record.file_id,
                                                 TRXFileStatusEnum.Error.value, TRXFileRecord)

            for sgmca_file_id in aggregate_transcripts:
                total_asrtext_list = []
                sgmca_file_record = DbService.get_file_record_for_file_id(session, sgmca_file_id)
                for single_asrtext in aggregate_transcripts[sgmca_file_id]:
                    total_asrtext_list += single_asrtext

                total_asrtext = total_asrtext_list
                updated_sgmca_record = TranscriptionService.prepare_transcription_output_files(
                    session, sgmca_file_record, total_asrtext)

                if updated_sgmca_record:
                    log.info(
                        "Transcription was successful, now updating File record with information about transcription output file outputs")
                    updated_sgmca_record.output_file_uri_audio_converted = updated_sgmca_record.output_file_uri_audio
                    if DbService.update_output_file_details(session, updated_sgmca_record):
                        log.info("SGMCA output file information now saved into database")
                    else:
                        error_message = "An error occurred while storing SGMCA output file information into the database"
                        log.error(error_message)
                        log.info(
                            f"Now marking the file record with file_id = {file_record.file_id} with an Error status")
                        DbService.update_file_status(session, updated_sgmca_record.file_id, FileStatusEnum.Error.value)

        log.info("We are done now, closing Database connection and returning a success response")
        session.close()
        return

    @classmethod
    def transcribe_file_using_phoenix(self, session: Session, file_record: FileRecord) -> FileRecord:    
        username = config.phoenix_username
        password = config.phoenix_password
        file_id = file_record.file_id
        task_record = DbService.get_task_record_by_task_id(session, file_record.task_id)

        file_name = file_record.input_file_original_name
        is_paylod_type_with_and_without_diarization = task_record.requested_payload == PayloadTypesEnum.Payload_AudioPlainTextWithAndWithOutDiarizationEncrypted.value

        file_with_type = FileFormatType(file_name).get_file_type(
            is_paylod_type_with_and_without_diarization=is_paylod_type_with_and_without_diarization)

        log.info(f"Convert file {file_id} if needed.")
        log.info("It is usually needed for files in proprietary formats (e.g SGMCA) or files that need to return a specific format to the end user (e.g. Opus to MP3).")

        # save time by not converting if audio file comes from CaseTestify
        if file_with_type.convert_to_format and task_record.requested_payload not in [PayloadTypesEnum.Payload_CaseTestify.value]:
            file_with_type.path_to_temporary_file = FileService.stage_local_copy_of_file(file_record.input_file_uri)
            try:
                file_record = TranscriptionService.convert_file_format(
                    file_with_type, file_record,
                    is_paylod_type_with_and_without_diarization=is_paylod_type_with_and_without_diarization
                )
            except Exception as e:
                log.error(f"Error trying to convert file format for file_id = {file_id}")
                log.exception(e)
                return None

        log.info(f"Fetching audio file for file_id = {file_id} from local storage")
        local_audio_file_path = FileService.stage_local_copy_of_file(file_record.input_file_to_transcribe_uri)
        _, ext = os.path.splitext(local_audio_file_path)
        if local_audio_file_path:
            log.info(f"Successfully fetched audio file at: {local_audio_file_path}")
        else:
            log.error(f"An error occurred while fetching the audio file for file_id = {file_id}")
            return None

        log.info(f"Now checking to see if a video stream exists in the file with file_id = {file_record.file_id}")
        if FileService.check_if_video_stream_exists(local_audio_file_path):
            log.info(f"A video stream was detected, now removing this video stream")
            FileService.remove_video_stream(local_audio_file_path)
            log.info(f"Video stream removed from the file with file_id = {file_record.file_id}")

        ph_configs = compose_ph_config(session, file_record.file_id)

        if ext == '.wav':
            filetype = 'wav'
        else:
            filetype = 'mpg'

        # ---------------------------------------------------------------
        # CHANGED: Replace direct Phoenix HTTP call with RabbitMQ publish
        # ---------------------------------------------------------------

        try:
            log.info(f"Connecting to RabbitMQ to publish ASR job for file_id = {file_id}")

            credentials = pika.PlainCredentials("phoenix", "phoenix")
            parameters = pika.ConnectionParameters(
            host="localhost",
            port=5672,
            virtual_host="phoenix",
            credentials=credentials
)
            connection = pika.BlockingConnection(parameters)
            channel = connection.channel()

            # Declare both queues — safe even if already exists
            channel.queue_declare(queue="asr-inference-queue", durable=True)
            channel.queue_declare(queue="asr-result-queue", durable=True)

            # Build job payload
            job_payload = {
                "task_id": file_record.task_id,
                "file_id": str(file_record.file_id),
                "file_path": local_audio_file_path,
                "filetype": filetype,
                "ph_config": ph_configs,
                "result_queue": "asr-result-queue"
            }

            # Publish to asr-inference-queue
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

            log.info(f"Successfully published job to asr-inference-queue for file_id = {file_id}")
            log.info(f"Job payload: {json.dumps(job_payload)}")

            # ---------------------------------------------------------------
            # STATUS TRACKING — Mark file as ASR_Queued after publishing
            # ---------------------------------------------------------------
            log.info(f"Updating file status to ASR_Queued for file_id = {file_id}")
            DbService.update_file_status(session, file_record.file_id, FileStatusEnum.ASR_Queued.value)
            DbService.update_file_notes(
                session, file_record.file_id,
                f"Job published to asr-inference-queue. Waiting for ASR worker to pick up."
            )
            log.info(f"File status updated to ASR_Queued for file_id = {file_id}")

            return file_record

        except Exception as e:
            log.error(f"Failed to publish job to asr-inference-queue for file_id = {file_id}")
            log.error(str(e))
            DbService.update_file_status(session, file_record.file_id, FileStatusEnum.Error.value)
            DbService.update_file_notes(session, file_record.file_id, f"Failed to publish to RabbitMQ: {str(e)}")
            return None

    @classmethod
    def prepare_transcription_output_files(self, session, file_record, json_data, without_diarization=False) -> bool:
        log.info("Now preparing the transcription output files")

        file_id = str(file_record.file_id)
        task_record = DbService.get_task_record_by_task_id(session, file_record.task_id)
        log.info("Added file_id to JSON response")

        # if remote_speaker_config is present for the submitted audio file, it's fine to permanently modify speaker labels in the transcription JSON and not keep the original
        if file_record.remote_speaker_config and not task_record.skip_speaker_id:
            TranscriptionService.add_remote_speaker_labels(json_data, file_record.remote_speaker_config)

        plaintext_transcript = TranscriptionService.get_plain_transcript(json_data, task_record, without_diarization)

        json_data_with_id = TranscriptionService.add_file_id(json_data, file_id)

        json_transcript = json.dumps(json_data_with_id, indent=4)
        log.info("Pretty printed JSON response to obtain JSON transcript")

        crc = TranscriptionService.calculate_crc(json_transcript)
        log.info("Calculated encryption crc")

        # Calling encryption service to compose encrypted json file, which includes file ID
        log.info("Now preparing encrypted version of JSON transcript")
        encrypted_json_file_data = EncryptionService.encrypt_json(json_transcript)
        json_file_data = bytes(json_transcript, "UTF-8")
        log.info("Encryption complete")

        if not without_diarization:
            json_file_location = FileService.store_transcription_file_wrapper(
                f"{file_id}.json", json_file_data, "Unecrypted JSON")

        encrypted_filename = f"{file_id}_encrypted.json" if not without_diarization else f"{file_id}_no_diarization_encrypted.json"
        encrypted_json_file_location = FileService.store_transcription_file_wrapper(
            encrypted_filename, encrypted_json_file_data, "Encrypted JSON")

        text_filename = f"{file_id}.txt" if not without_diarization else f"{file_id}_no_diarization.txt"
        plaintext_file_data = bytes(plaintext_transcript, "UTF-8")
        text_file_location = FileService.store_transcription_file_wrapper(
            text_filename, plaintext_file_data, "PlainText")

        crc_file_data = bytes(crc, "UTF-8")
        crc_filename = f"{file_id}.crc.txt" if not without_diarization else f"{file_id}_no_diarization.crc.txt"
        crc_file_location = FileService.store_transcription_file_wrapper(crc_filename, crc_file_data, "CRC")

        if without_diarization:
            if encrypted_json_file_location and text_file_location:
                file_record.output_file_uri_plaintext_no_diarization = text_file_location
                file_record.output_file_uri_json_encrypted_no_diarization = encrypted_json_file_location
                file_record.output_file_uri_crc_no_diarization = crc_file_location
                file_record.output_file_size_plaintext_no_diarization = len(plaintext_file_data)
                file_record.output_file_size_json_encrypted_no_diarization = len(encrypted_json_file_data)
                file_record.output_file_size_crc_no_diarization = len(crc_file_data)
                file_record.number_of_words_in_transcription_no_diarization = TranscriptionService.get_number_of_words(
                    json_data)
            else:
                return None
        else:
            if json_file_location and text_file_location:
                file_record.output_file_uri_plaintext = text_file_location
                file_record.output_file_uri_json = json_file_location
                file_record.output_file_uri_json_encrypted = encrypted_json_file_location
                file_record.output_file_uri_crc = crc_file_location
                file_record.output_file_size_plaintext = len(plaintext_file_data)
                file_record.output_file_size_json = len(json_file_data)
                file_record.output_file_size_json_encrypted = len(encrypted_json_file_data)
                file_record.output_file_size_crc = len(crc_file_data)
                file_record.number_of_words_in_transcription = TranscriptionService.get_number_of_words(json_data)
                log.info("Transcription output files are ready and in place.")
            else:
                return None
        return file_record

    @classmethod
    def add_file_id(self, json_data, file_id_string):
        file_id = {'file_id': file_id_string}
        if json_data == {}:
            return [file_id]
        if type(json_data) is list:
            json_data.insert(0, file_id)
            return json_data
        elif type(json_data) is dict:
            return [file_id, json_data]

    @classmethod
    def calculate_crc(self, json_data):
        return hex(binascii.crc32(json_data.encode('ascii')))

    @classmethod
    def add_remote_speaker_labels(self, json_data, remote_speaker_config):
        remote_speaker_config_json = json.loads(remote_speaker_config)
        speaker_channel_map = {}
        for remote_channel in remote_speaker_config_json:
            speaker_channel_map[str(int(remote_channel["channel_number"])+1)] = remote_channel["speaker_name"]

        for exchange in json_data:
            speaker_num_id = ""
            remote_speaker_label = ""
            for word in exchange["word_list"]:
                speaker_num_id = str(word["speaker"])
                orig_speaker_label = f"SPEAKER {speaker_num_id}"
                remote_speaker_label = f"{(speaker_channel_map.get(str(word['speaker'])))}"
                label_length_diff = len(remote_speaker_label) - len(orig_speaker_label)
                if remote_speaker_label:
                    word["speaker"] = remote_speaker_label.upper() + ": "
                    word["start_pos"] = int(word["start_pos"]) + label_length_diff
            final_text = exchange.get("final_text")
            if final_text:
                final_text = re.sub(rf"^{orig_speaker_label}\: +",
                                    f"{remote_speaker_label}:  ".upper(), final_text, flags=re.IGNORECASE)
                exchange["final_text"] = final_text

    @classmethod
    def get_plain_transcript(self, json_data, task_record, skip_diarization=False):
        utterance_list = []
        skip_speaker_id = task_record.skip_speaker_id
        skip_qac = task_record.skip_qac
        skip_pp = task_record.skip_pp
        if json_data == {}:
            return ""
        if skip_pp:
            for utterance in json_data:
                if "asr_text" in utterance:
                    asr_text = utterance["asr_text"].lower()
                    if not skip_speaker_id and not skip_diarization:
                        asr_text = "SPEAKER " + str(utterance["word_list"][0]["speaker"])+":  " + asr_text
                    utterance_list.append(str(asr_text))
            if skip_speaker_id or skip_diarization:
                return " ".join(utterance_list)
            return "\n".join(utterance_list)

        sp_id_regex = '^[^:]+?: +'
        reg = re.compile(sp_id_regex, flags=re.IGNORECASE)

        for utterance in json_data:
            if "final_text" in utterance:
                final_text = utterance["final_text"]
                if "word_list" in utterance:
                    for wrd in utterance["word_list"]:
                        if wrd["bos"] == True:
                            l = wrd["start_pos"]
                            final_text = ''.join([final_text[:l], final_text[l].upper(), final_text[l + 1:]])
                if not skip_qac:
                    qac = utterance["qac"]
                    if skip_speaker_id:
                        final_text = reg.sub("", final_text)
                        final_text = qac + ":  " + final_text
                    else:
                        if qac in {"Q", "A"}:
                            final_text = reg.sub("", final_text)
                            final_text = qac + "  " + final_text
                else:
                    if skip_speaker_id:
                        final_text = reg.sub("", final_text)
                utterance_list.append(str(final_text))
        return "\n".join(utterance_list)

    @classmethod
    def get_number_of_words(self, json_data):
        wrd_count = 0
        if json_data == {}:
            return 0
        for utterance in json_data:
            if "asr_text" in utterance:
                wrd_count += len(utterance["asr_text"].split())
        return wrd_count

    @classmethod
    def convert_file_format(self, file_with_type, file_record, is_paylod_type_with_and_without_diarization=False):

        converted_file_with_type = getattr(ConversionService, file_with_type.convert_to_format)(file_with_type)
        if isinstance(file_with_type, FileFormatSgmca):
            if is_paylod_type_with_and_without_diarization:
                wav_file_with_type = converted_file_with_type[0]
                wav_file_with_type.store_audio_file()
                remove_local_file(wav_file_with_type.path_to_temporary_file)
                file_record.input_file_to_transcribe_uri = wav_file_with_type.file_info__uri
                # SGMCA -> WAV does not return original file. It always returns converted file.
                # Set to wav for output
                file_record.output_file_uri_audio_converted = wav_file_with_type.file_info__output_audio_file_location
                # Input and Output file preserve length
                file_record.input_file_length = wav_file_with_type.file_info__length
                # Save sgmca segments.
                json_data_with_id = TranscriptionService.add_file_id(converted_file_with_type[1], file_record.file_id)
                json_file_data = bytes(json.dumps(json_data_with_id, indent=4), "UTF-8")
                chunk_file_location = FileService.store_transcription_file_wrapper(
                    f"{file_record.file_id}_audio_chunk_segments.json", json_file_data, "Chunk Segments")
                file_record.output_file_uri_json_audio_chunk_segments = chunk_file_location
            else:
                '''
                SGMCA files that are coming directly from the user have very special requirements.
                1. They must be returned as MP3 conversions even though requested payload 0 states that returned audio files need to be in original format.
                (Opus files have the same requirement; no other file formats currently do)
                2. They must be converted to Ogg format prior to being sent to Phoenix Batch. This is due to issues with timeout in Batch if we were to process large SGMCA files Batch-side.
                3. The actual SGMCA file is never returned in any circumstance and is basically abandoned after it's converted to Ogg.
                As a result, some manual cleanup of files in Azure is required:
                1. Delete MP3 conversion from the "input" directory (it's not used anywhere at all)
                2. Delete Ogg conversion from the "output" directory (it's not used anywhere at all)
                3. Delete SGMCA from "output" after the conversion to Ogg and MP3 (this happens in "convert_sgmca2mp3" in "conversion_service"). SGMCA in "input" will be removed by cleanup service.
                '''
                ogg_file_with_type = converted_file_with_type[0]
                sgmca_file_audio_length = ogg_file_with_type.file_info__length
                ogg_file_with_type.store_audio_file()
                ogg_file_with_type.file_info__length = sgmca_file_audio_length
                mp3_file_with_type = converted_file_with_type[1]
                mp3_file_with_type.store_audio_file()
                mp3_file_with_type.file_info__length = sgmca_file_audio_length

                # Start manually cleaning up files in Azure
                # SGMCA, Ogg, and MP3 files share the same blob storage
                file_system, _, _ = file_with_type.get_file_system_and_base_paths()
                # 1. Remove Ogg file from "output" in Azure
                delete_file_from_azure(file_system, ogg_file_with_type.file_info__output_audio_file_location)
                # 2. Remove MP3 file from "input" in Azure
                delete_file_from_azure(file_system, mp3_file_with_type.file_info__uri)
                # 3. Remove SGMCA file from "output" in Azure
                #    Cleanup service will remove it from "input"
                delete_file_from_azure(file_system, file_record.output_file_uri_audio)
                # Done manually cleaning up files in Azure
                remove_local_file(mp3_file_with_type.path_to_temporary_file)
                remove_local_file(ogg_file_with_type.path_to_temporary_file)
                file_record.input_file_to_transcribe_uri = ogg_file_with_type.file_info__uri
                file_record.output_file_uri_audio_converted = mp3_file_with_type.file_info__output_audio_file_location
                file_record.output_file_uri_audio = file_record.output_file_uri_audio_converted
                file_record.input_file_length = ogg_file_with_type.file_info__length
        else:
            converted_file_with_type.store_audio_file()
            try:
                Path(converted_file_with_type.path_to_temporary_file).unlink(missing_ok=True)
                log.info(f"-- Deleted {converted_file_with_type.path_to_temporary_file}")
            except Exception as e:
                log.error(exception_message_gen(
                    e, f"Failed to delete temporary file {converted_file_with_type.path_to_temporary_file}"))
            if isinstance(file_with_type, FileFormatOpus):
                '''
                Opus files that are coming directly from the user have special requirements.
                1. They must be returned as MP3 conversions even though requested payload 0 states that returned audio files need to be in original format.
                    (SGMCA files have the same requirement; no other file formats currently do)
                2. The actual Opus file is never returned to the user but it is sent to Phoenix Batch and thus recorded in the database as "input".
                As a result, some manual cleanup of files in Azure is required:
                1. Delete MP3 conversion from the "input" directory (it's not used anywhere at all)
                2. Delete Ogg conversion from the "output" directory (it's not used anywhere at all)
                '''
                # Start manually cleaning up files in Azure
                # SGMCA, Ogg, and MP3 files share the same blob storage
                file_system, _, _ = file_with_type.get_file_system_and_base_paths()
                # 1. Remove MP3 file from "input" in Azure
                try:
                    file_system.rm(converted_file_with_type.file_info__uri)
                    log.info(
                        f"Removed {converted_file_with_type.file_info__uri} from Azure (it's invisible to cleanup_service)")
                except Exception as e:
                    log.error(exception_message_gen(
                        e, f"Failed to remove file {converted_file_with_type.file_info__uri} from Azure."))
                # 2. Remove Opus file from "output" in Azure
                try:
                    file_system.rm(file_record.output_file_uri_audio)
                    log.info(
                        f"Removed {file_record.output_file_uri_audio} from Azure (it's invisible to cleanup_service)")
                except Exception as e:
                    log.error(exception_message_gen(
                        e, f"Failed to remove file {file_record.output_file_uri_audio} from Azure."))
                # Done manually cleaning up files in Azure

            file_record.output_file_uri_audio_converted = converted_file_with_type.file_info__output_audio_file_location
            if isinstance(file_with_type, FileFormatOpus):
                file_record.output_file_uri_audio = file_record.output_file_uri_audio_converted
        log.info(f"""File record after Conversion:
            file_id = {file_record.file_id},
            task_id = {file_record.task_id},
            apex_job_file_id = {file_record.apex_job_file_id},
            upload_time = {file_record.upload_time},
            input_file_original_name = {file_record.input_file_original_name},
            input_file_uri = {file_record.input_file_uri},
            input_file_length = {file_record.input_file_length},
            input_file_fingerprint_md5 = {file_record.input_file_fingerprint_md5},
            input_file_fingerprint_sha1 = {file_record.input_file_fingerprint_sha1},
            input_file_original_number_of_channels = {file_record.input_file_original_number_of_channels},
            input_file_original_sample_rate = {file_record.input_file_original_sample_rate},
            input_file_original_bit_rate = {file_record.input_file_original_bit_rate},
            input_file_original_encoding = {file_record.input_file_original_encoding},
            input_file_size = {file_record.input_file_size},
            input_file_to_transcribe_uri = {file_record.input_file_to_transcribe_uri},
            output_file_uri_audio = {file_record.output_file_uri_audio},
            output_file_uri_audio_converted = {file_record.output_file_uri_audio_converted},
            output_file_uri_plaintext = {file_record.output_file_uri_plaintext},
            output_file_uri_json = {file_record.output_file_uri_json},
            output_file_uri_json_encrypted ={file_record.output_file_uri_json_encrypted},
            output_file_uri_crc = {file_record.output_file_uri_crc},
            output_file_size_plaintext = {file_record.output_file_size_plaintext},
            output_file_size_json = {file_record.output_file_size_json},
            output_file_size_json_encrypted = {file_record.output_file_size_json_encrypted},
            output_file_size_crc = {file_record.output_file_size_crc},
            number_of_words_in_transcription = {file_record.number_of_words_in_transcription},
            output_file_download_timestamp = {file_record.output_file_download_timestamp},
            current_status = {file_record.current_status},
            notes = {file_record.notes}
            """)
        '''
        TODO
        # We are removing the use of Conversion_In_Progress status for now until Maxscribe is ready to deal with this status.
        if DbService.update_file_status(session, file_id, FileStatusEnum.Conversion_In_Progress.value):
            log.info(f'File status for file {file_id} updated as Conversion_In_Progress in the database')
        else:
            log.error(f"Failed to update File record in the database")
        '''

        return file_record

    @classmethod
    def update_time_offset(self, json_data, time_offset: float):
        if round(time_offset, 2) == 0:
            return json_data[1:]
        else:
            for exch in json_data[1:]:
                for wl_word in exch["word_list"]:
                    wl_word["time"] += time_offset
        return json_data[1:]
