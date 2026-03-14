from datetime import datetime
from config.config import AppConfig
from log.logger import getAppLogger
from sqlalchemy.orm import Session
from services.db_service import DbService
from models.db.records import TaskRecord, TRXFileRecord
from models.constants.file_status import FileStatusEnum, TRXFileStatusEnum
from models.constants.file_types import FileTypesEnum
from models.constants.file_format_types import FileFormatType, FileFormatOpen, FileFormatSgmca
from models.constants.payload_types import PayloadTypesEnum
from models.constants.error_codes import ErrorCodesEnum
from models.common.framework_models import ReturnModel
import json
import binascii
from services.common_utils import compile_error_report, exception_message_gen

app_config = AppConfig.get_config()
log = getAppLogger()


class TaskRecordService:

    @classmethod
    def get_task(self, session: Session, task_id: str):
        try:
            task_record = DbService.get_task_record_by_task_id(session, task_id)
            if not task_record:
                log.error(f"Could not find a task in the database with task_id = {task_id}")
                return None
            log.info("task_record fetched")
            return task_record
        except Exception as e:
            log.error(exception_message_gen(
                e, f"An unexpected error occurred while fetching task with task_id = {task_id}"))
            return None

    @classmethod
    def get_output_file_locations_for_task(self, session: Session, task_id: str):
        from services.transcription_service import TranscriptionService
        file_locations = []
        try:
            log.info(f"Fetching task record for task with task_id = {task_id}")
            task_record = DbService.get_task_record_by_task_id(session, task_id)
            log.info(f"Fetching file records from the database for task_id = {task_id} (if any)")
            file_records = DbService.get_file_records_for_task_id(session, task_id)

            if not file_records:
                log.error(f"No file records were found for task_id = {task_id}")
                return None
            log.info("Successfully fetched File records.")
            for file_record in file_records:
                if task_record.requested_payload in [PayloadTypesEnum.Payload_TRX_OriginalAudioPlaintextEncryptedJson.value]:
                    if str(file_record.input_file_original_name).endswith(".sgmca"):
                        continue
                if task_record.requested_payload in [
                    PayloadTypesEnum.Payload_TRX_SgmcaAudioNoPlaintextEncryptedJson.value,
                    PayloadTypesEnum.Payload_TRX_SgmcaAudioPlaintextEncryptedJson.value
                ]:
                    if not str(file_record.input_file_original_name).endswith(".sgmca"):
                        continue
                if file_record.current_status in [FileStatusEnum.Transcription_Completed.value, FileStatusEnum.Transcription_Downloaded_By_Customer.value] and file_record.output_file_deleted == False:
                    file_locations.append(
                        {
                            "original_audio_file_name": file_record.input_file_original_name,
                            "text_file_location": file_record.output_file_uri_plaintext,
                            "json_file_location": file_record.output_file_uri_json,
                            "encrypted_json_file_location": file_record.output_file_uri_json_encrypted,
                            "crc_file_location": file_record.output_file_uri_crc,
                            "audio_file_location": file_record.input_file_uri,
                            "output_audio_file_location": file_record.output_file_uri_audio,
                            "output_audio_file_converted_location": file_record.output_file_uri_audio_converted,
                            "text_file_location_no_diarization": file_record.output_file_uri_plaintext_no_diarization,
                            "encrypted_json_file_location_no_diarization": file_record.output_file_uri_json_encrypted_no_diarization,
                            "crc_file_location_no_diarization": file_record.output_file_uri_crc_no_diarization,
                            "audio_chunk_segment": file_record.output_file_uri_json_audio_chunk_segments,
                        }
                    )

            log.info(f"Successfully fetched the following records from the database: {file_locations}")
        except Exception as e:
            log.error(exception_message_gen(
                e, f"An error occurred while obtaining the File records for task_id = {task_id}"))
            return None

        return file_locations

    @classmethod
    def get_file_statuses_for_task(self, session: Session, task_id: str):

        task_record = DbService.get_task_record_by_task_id(session, task_id)

        try:
            try:
                # we need to check both db tables that have file records
                file_records = DbService.get_file_records_for_task_id(session, task_id)
                file_records_trx = DbService.get_file_records_for_task_id(session, task_id, TRXFileRecord)

                if file_records:
                    log.warning(f"Found file records for task_id={task_id}")
                else:
                    log.warning(f"Unable to find file records for task_id={task_id}")
                if file_records_trx:
                    log.warning(f"Found TRX file records for task_id={task_id}")
                else:
                    log.warning(f"Unable to find TRX file records for task_id={task_id}")

            except Exception as e:
                log.error(exception_message_gen(e, f"Problem getting task records from table files during status check"))

            if task_record.requested_payload in [
                PayloadTypesEnum.Payload_TRX_OriginalAudioPlaintextEncryptedJson.value,
                PayloadTypesEnum.Payload_TRX_SgmcaAudioNoPlaintextEncryptedJson.value,
                PayloadTypesEnum.Payload_TRX_SgmcaAudioPlaintextEncryptedJson.value
            ]:
                statuses_for_all_files = {}
                for file_record_trx in file_records_trx:
                    files_for_response_sgmca = DbService.get_related_files_by_filetype(
                        session, file_record_trx.task_id, "sgmca")
                    file_received_timestamp = file_record_trx.upload_time.isoformat(sep='T', timespec='auto')
                    file_transcribed_timestamp = DbService.get_transcription_completion_time(
                        session, file_record_trx.file_id)
                    if file_transcribed_timestamp:
                        file_transcribed_timestamp = file_transcribed_timestamp.isoformat(sep='T', timespec='auto')
                    if file_record_trx.input_file_deleted == True:
                        current_status_code = TRXFileStatusEnum.Deleted.value
                        status_description = TRXFileStatusEnum.Deleted.name
                    else:
                        current_status_code = file_record_trx.current_status
                        status_description = DbService.get_description_of_file_status(
                            file_record_trx.current_status, TRXFileStatusEnum)
                    statuses_for_all_files["input_from_client"] = {"file_name": file_record_trx.input_file_original_name,
                                                                   "file_size": file_record_trx.input_file_size,
                                                                   "file_type": FileTypesEnum.trx_file.value,
                                                                   "file_id": file_record_trx.file_id,
                                                                   "current_status_code": current_status_code,
                                                                   "current_status": status_description,
                                                                   "received_at": file_received_timestamp}
                    sgmca_file_list = []
                    for result_sgmca in files_for_response_sgmca:
                        result_sgmca_file_id = result_sgmca[0]
                        sgmca_file_record = DbService.get_file_record_for_file_id(session, result_sgmca_file_id)
                        current_status_code = sgmca_file_record.current_status
                        status_description = DbService.get_description_of_file_status(
                            sgmca_file_record.current_status, FileStatusEnum)
                        error_list_sgmca = compile_error_report(session, task_id, "file_id", result_sgmca_file_id)
                        files_for_response_open = DbService.get_related_files_by_filetype(
                            session, file_record_trx.task_id, "open")
                        open_format_file_list = []
                        for result_open in files_for_response_open:
                            result_open_file_id = result_open[0]
                            open_format_file_record = DbService.get_file_record_for_file_id(
                                session, result_open_file_id)
                            current_status_code = open_format_file_record.current_status
                            status_description = DbService.get_description_of_file_status(
                                open_format_file_record.current_status, FileStatusEnum)
                            error_list_open = compile_error_report(session, task_id, "file_id", result_open_file_id)
                            files_for_response_proprietary = DbService.get_related_files_by_filetype(
                                session, file_record_trx.task_id, "input", result_open_file_id, "open")
                            proprietary_file_list = []
                            for result_proprietary in files_for_response_proprietary:
                                result_proprietary_file_name = result_proprietary[0]
                                error_list_proprietary = compile_error_report(
                                    session, task_id, "file_name", result_proprietary_file_name)
                                proprietary_file_list.append({"file_name": result_proprietary[0],
                                                              "file_type": FileTypesEnum.input_file.value,
                                                              "errors": error_list_proprietary})
                            open_format_file_list.append({"file_name": open_format_file_record.input_file_original_name,
                                                          "file_type": FileTypesEnum.input_file.value,
                                                          "file_id": open_format_file_record.file_id,
                                                          "md5_hash": open_format_file_record.input_file_fingerprint_md5,
                                                          "sha1_hash": open_format_file_record.input_file_fingerprint_sha1,
                                                          "current_status_code": current_status_code,
                                                          "current_status": status_description,
                                                          "received_at": open_format_file_record.upload_time.isoformat(sep='T', timespec='auto'),
                                                          "transcribed_at": file_transcribed_timestamp,
                                                          "errors": error_list_open,
                                                          "proprietaryformat_input_files": proprietary_file_list})
                        sgmca_file_list.append({"file_name": sgmca_file_record.input_file_original_name,
                                                "file_type": FileTypesEnum.output_file.value,
                                                "file_id": sgmca_file_record.file_id,
                                                "md5_hash": sgmca_file_record.input_file_fingerprint_md5,
                                                "sha1_hash": sgmca_file_record.input_file_fingerprint_sha1,
                                                "current_status_code": current_status_code,
                                                "current_status": status_description,
                                                "received_at": sgmca_file_record.upload_time.isoformat(sep='T', timespec='auto'),
                                                "errors": error_list_sgmca,
                                                "openformat_input_files": open_format_file_list})
                    statuses_for_all_files["output_from_pod"] = sgmca_file_list
            else:
                statuses_for_all_files = []
                for file_record in file_records:
                    if file_record.input_file_original_name.endswith(".sgmca") and file_records_trx:
                        continue
                    file_received_timestamp = file_record.upload_time.isoformat(sep='T', timespec='auto')
                    file_transcribed_timestamp = DbService.get_transcription_completion_time(
                        session, file_record.file_id)
                    if file_transcribed_timestamp:
                        file_transcribed_timestamp = file_transcribed_timestamp.isoformat(sep='T', timespec='auto')
                    if file_record.output_file_deleted == True:
                        current_status_code = FileStatusEnum.Deleted.value
                        status_description = FileStatusEnum.Deleted.name
                    else:
                        current_status_code = file_record.current_status
                        status_description = DbService.get_description_of_file_status(
                            file_record.current_status, FileStatusEnum)
                    statuses_for_all_files.append({"file_name": file_record.input_file_original_name,
                                                   "file_type": FileTypesEnum.input_file.value,
                                                   "file_id": file_record.file_id,
                                                   "md5_hash": file_record.input_file_fingerprint_md5,
                                                   "sha1_hash": file_record.input_file_fingerprint_sha1,
                                                   "current_status_code": current_status_code,
                                                   "current_status": status_description,
                                                   "received_at": file_received_timestamp,
                                                   "transcribed_at": file_transcribed_timestamp,
                                                   "notes": file_record.notes})

            return statuses_for_all_files
        except Exception as e:
            log.error(exception_message_gen(e, f"Unexpected error when getting file status"))
            return None

    @classmethod
    def update_relevant_file_download_timestamps_for_task(self, session: Session, task_id: str, timestamp: datetime):
        try:
            task_downloaded = False
            file_records = DbService.get_file_records_for_task_id(session, task_id)
            if not file_records:
                return False
            for file_record in file_records:
                file_id = file_record.file_id
                if file_record.current_status in [FileStatusEnum.Transcription_Completed.value] and file_record.output_file_deleted == False:
                    task_downloaded = True
                    DbService.update_output_file_download_timestamp(session, file_id, timestamp)
                    DbService.update_file_status(
                        session, file_id, FileStatusEnum.Transcription_Downloaded_By_Customer.value)

            if task_downloaded:
                trx_input_files = DbService.get_file_records_for_task_id(session, task_id, TRXFileRecord)
                for trx_input_file in trx_input_files:
                    log.info(
                        f"Updating the status for TRX file with file_id = {trx_input_file.file_id} to Ready_For_Cleanup")
                    DbService.update_file_status(session, trx_input_file.file_id,
                                                 TRXFileStatusEnum.Ready_For_Cleanup.value, TRXFileRecord)

            log.info("Successfully updated relevant file download stamps for files in task")
            return True
        except Exception as e:
            log.error(exception_message_gen(e, f"Failed to update file download stamps for files in task"))
            return False

    @classmethod
    def set_billing_information_for_task(self, session: Session, task_id: str, apex_job_order_id: str, apex_job_file_ids: dict, apex_audio_guid: str, apex_job_id: str, apex_job_name: str):
        try:
            DbService.update_apex_information_for_task(
                session, task_id, apex_job_order_id, apex_audio_guid, apex_job_id, apex_job_name)
            file_records = DbService.get_file_records_for_task_id(session, task_id)
            file_records_trx = DbService.get_file_records_for_task_id(session, task_id, TRXFileRecord)
            '''
            file_records_trx will always be "None" if there are no records for the task_id in the trx_file db table.
            It is used as an indicator of whether we're dealing with SGMCA files that come from processing TRX files, or with SGMCA files that are submitted by the user.
            There will never be a situation where both SGMCA and TRX files will be submitted by the user values (there's a check for that elsewhere)"
            '''
            if not file_records:
                return
            for file_record in file_records:
                file_with_type = FileFormatType(file_record.input_file_original_name).get_file_type()
                if file_record.input_file_deleted:
                    continue
                if not (isinstance(file_with_type, FileFormatOpen) or isinstance(file_with_type, FileFormatSgmca)):
                    log.info(
                        f"Only open format files and some SGMCA files are subject to billing. Skipping file_id = {file_record.file_id}")
                    continue
                if isinstance(file_with_type, FileFormatSgmca) and file_records_trx:
                    log.info(
                        f"SGMCA files only subject to billing if no TRX records found. Skipping file_id = {file_record.file_id}")
                    continue

                if file_record.current_status not in [FileStatusEnum.Rejected.value, FileStatusEnum.Storage_Failure.value, FileStatusEnum.Error.value]:
                    file_name = file_record.input_file_original_name
                    apex_job_file_id = apex_job_file_ids[file_name]
                    file_id = file_record.file_id
                    log.info(f"Updating Apex job file id for file_id = {file_id}")
                    DbService.update_apex_job_file_id_for_file(session, file_id, apex_job_file_id)
            log.info("Successfully stored Apex billing information in task and file records")
        except Exception as e:
            log.error(exception_message_gen(e, f"Failed to store Apex billing information in task and file records"))

    @classmethod
    def get_task_status(self, task_record: TaskRecord, file_statuses):
        task_ready_for_download = True
        task_completion_time = task_record.creation_time.isoformat(sep='T', timespec='auto')
        issue_count = 0
        at_least_one_input_file_exists = False

        file_statuses_list = []
        for file_status_info in file_statuses:
            if file_status_info == "input_from_client":
                file_status = file_statuses["input_from_client"]
                file_statuses_list.append(file_status)
            elif file_status_info == "output_from_pod":
                file_statuses_sgmca = file_statuses["output_from_pod"]
                for file_status_sgmca in file_statuses_sgmca:
                    file_statuses_list.append(file_status_sgmca)
                    if "openformat_input_files" in file_status_sgmca:
                        file_statuses_open = file_status_sgmca["openformat_input_files"]
                        for file_status_open in file_statuses_open:
                            file_statuses_list.append(file_status_open)
            else:
                file_statuses_list.append(file_status_info)

        for file_status in file_statuses_list:
            current_file_status_code = file_status.get("current_status_code")
            if not current_file_status_code:    # input .trm, .dcr files have no status code
                continue
            file_type = file_status["file_type"]

            if file_type == FileTypesEnum.input_file.value:
                at_least_one_input_file_exists = True

            if current_file_status_code in [FileStatusEnum.Deleted.value, TRXFileStatusEnum.Deleted.value]:
                # Deleted files are considered issues that count towards downloadability
                issue_count += 1
                continue
            elif current_file_status_code in [FileStatusEnum.Transcription_Completed.value, FileStatusEnum.Transcription_Downloaded_By_Customer.value]:
                if file_type == FileTypesEnum.output_file.value:
                    continue
                current_file_transcribed_at = file_status["transcribed_at"]
                if current_file_transcribed_at and current_file_transcribed_at > task_completion_time:
                    task_completion_time = current_file_transcribed_at
                continue
            elif current_file_status_code in [FileStatusEnum.Sgmca_Audio_Created.value]:
                continue
            elif current_file_status_code in [FileStatusEnum.Rejected.value]:
                # status Rejected is applied to non-audio files that are ineligible for transcription
                # it counts towards downloadability in case the only files submitted were non-audio
                issue_count += 1
                continue
            elif current_file_status_code in [FileStatusEnum.Storage_Failure.value, FileStatusEnum.Error.value, TRXFileStatusEnum.File_Conversion_Failure.value, TRXFileStatusEnum.File_Info_Request_Failure.value, TRXFileStatusEnum.File_Submission_Failure.value, TRXFileStatusEnum.Status_Request_Failure.value, TRXFileStatusEnum.SAS_Token_Create_Failure.value]:
                # any of the statusses above for at least one audio file currently indicate that downloadability is false
                # this may be changed when partial download is implemented
                task_ready_for_download = False
                task_completion_time = None
                break
            elif current_file_status_code in [TRXFileStatusEnum.Ready_For_Cleanup.value]:
                continue
            elif current_file_status_code in [TRXFileStatusEnum.Converted_Output_File_Download_Success.value]:
                continue
            elif current_file_status_code in [TRXFileStatusEnum.Transcription_Completed.value]:
                continue
            else:
                task_ready_for_download = False
                task_completion_time = None
                break

        # in the rare case that every single file has an issue, we are not ready for download
        if len(file_statuses) == issue_count:
            task_ready_for_download = False
            task_completion_time = None

        # in the rare case that only TRX files with Converted_Output_File_Download_Success status exist and the M4A merging is still ongoing, we are not ready for download
        if not at_least_one_input_file_exists:
            task_ready_for_download = False
            task_completion_time = None

        task_status = {
            "task_id": task_record.task_id,
            "task_creation_time": str(task_record.creation_time.isoformat(sep='T', timespec='auto')),
            "task_completion_time": str(task_completion_time),
            "task_ready_for_download": task_ready_for_download
        }

        return task_status

    @classmethod
    def get_apex_info_for_task(self, session, task_id):
        task_record = TaskRecordService.get_task(session, task_id)
        apex_job_order_id = task_record.apex_job_order_id
        apex_audio_guid = task_record.apex_audio_guid
        apex_job_id = task_record.apex_job_id
        apex_job_name = task_record.apex_job_name
        apex_file_info = []
        file_records = DbService.get_file_records_for_task_id(session, task_id)
        for file_record in file_records:
            apex_file_info.append({"file_id": file_record.file_id, "apex_file_id": file_record.apex_job_file_id,
                                  "file_name": file_record.input_file_original_name})

        apex_info = {"task_id": task_id,
                     "apex_job_order_id": apex_job_order_id,
                     "apex_job_id": apex_job_id,
                     "apex_audio_guid": apex_audio_guid,
                     "apex_job_name": apex_job_name,
                     "files": apex_file_info}

        log.info(f"Returning the following Apex information for task with task_id = {task_id}")
        log.info(json.dumps(apex_info))
        return apex_info

    def prepare_error_return_model(session, response_error_message, log_error_message="", error_codes=None):
        log_error_message = log_error_message or response_error_message
        error_codes_list = []
        if error_codes:
            for error_code in set(error_codes):
                error_codes_list.append({"error_code": error_code.value[0], "error_message": error_code.value[1]})
        log.error("Closing database connection")
        session.close()
        return ReturnModel[str].error(external_message=response_error_message, internal_message=log_error_message, error_codes=error_codes_list)
