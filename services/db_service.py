from sqlalchemy import create_engine, inspect, and_, or_
from datetime import datetime, timedelta, timezone
from sqlalchemy.orm import sessionmaker, scoped_session, Session
from models.db.orm_base import OrmBase
from config.config import AppConfig
from models.constants.file_status import FileStatusEnum
from models.constants.file_types import FileTypesEnum
from models.constants.error_codes import ErrorCodesEnum
from models.db.records import TaskRecord, FileRecord, AttemptRecord, TRXFileRecord, DeniedPKC, ErrorRecord, RelationshipRecord
from typing import List
import uuid
from sqlalchemy.schema import CreateSchema
from log.logger import getAppLogger

app_config = AppConfig.get_config()
log = getAppLogger()
MAX_NUMBER_OF_RETRIES = 3


def exception_message_gen(e: Exception, message_string=""):
    if message_string:
        return f"{message_string}\n{type(e).__name__}, {e.args}"
    return f"{type(e).__name__}, {e.args}"


# Create a db engine instance
engine = create_engine(app_config.db_backend_url, pool_pre_ping=True, echo=False, echo_pool=False)

active_schemas = inspect(engine).get_schema_names()

if app_config.azure_account_name not in active_schemas:
    engine.execute(CreateSchema(app_config.azure_account_name))

if "pkc_access_control" not in active_schemas:
    engine.execute(CreateSchema("pkc_access_control"))

# Create SessionLocal class from sessionmaker factory
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_celery_db_session():
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    return session


def get_session():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


class DbService:

    @classmethod
    def protected_commit(self, session: Session):
        for attempt_count in range(0, MAX_NUMBER_OF_RETRIES):
            try:
                log.info(f'Attempting database commit, attempt number {attempt_count + 1}')
                session.commit()
                log.info("Database commit was successful")
                break
            except Exception as e:
                log.error(exception_message_gen(e, "Database commit was unsuccessful"))
                log.error("Attempting to rollback the database")
                session.rollback()
                log.error("Database rollback complete")
                if (attempt_count + 1) == MAX_NUMBER_OF_RETRIES:
                    raise

    # Task Record DB-Service Methods
    # Functions to "create"/"add" db entries

    @classmethod
    def create_task_record(self, session: Session, token_information, file_name, skip_qac, skip_pp, skip_speaker_id, remote_channels, requested_payload, speaker_per_channel_list):
        try:
            log.info("Now attempting to create new task record in the database")
            new_task_id = str(uuid.uuid4())
            data = TaskRecord(task_id=new_task_id,
                              customer_id=token_information["user_name"],
                              apex_token=token_information["apex_token"] if "apex_token" in token_information else "-1",
                              original_upload_file_name=file_name,
                              is_upload_acceptable=False,
                              creation_time=datetime.now(timezone.utc),
                              skip_qac=skip_qac,
                              skip_pp=skip_pp,
                              skip_speaker_id=skip_speaker_id,
                              remote_channels=remote_channels,
                              requested_payload=requested_payload,
                              speaker_per_channel=speaker_per_channel_list
                              )
            session.add(data)
            DbService.protected_commit(session)
            session.refresh(data)
            log.info(f"""Added new Task Record to database with following information:
                        task_id = {new_task_id},
                        customer_id = {data.customer_id},
                        apex_token = {data.apex_token},
                        original_upload_file_name = {data.original_upload_file_name},
                        is_upload_acceptable = {data.is_upload_acceptable},
                        creation_time = {data.creation_time},
                        skip_qac = {data.skip_qac},
                        skip_pp = {data.skip_pp},
                        skip_speaker_id = {data.skip_speaker_id},
                        remote_channels = {data.remote_channels},
                        requested_payload = {data.requested_payload},
                        speaker_per_channel = {data.speaker_per_channel}"""
                     )
            return data
        except Exception as e:
            log.error(exception_message_gen(e, "Failed to create new Task record in the database"))
            return None

    # Functions to "update" db entries
    @classmethod
    def update_is_upload_acceptable(self, session: Session, task_id: str, is_upload_acceptable: bool):
        try:
            log.info(
                f"Attempting to update the Task with task_id = {task_id} to now have is_upload_acceptable value of {is_upload_acceptable}")
            data = session.query(TaskRecord).filter(TaskRecord.task_id == task_id).first()
            if not data:
                log.info(f"Cannot find a Task in the database with task_id = {task_id}")
                return
            data.is_upload_acceptable = is_upload_acceptable
            DbService.protected_commit(session)
            log.info("Successfully updated task information")
            return
        except Exception as e:
            log.error(exception_message_gen(e, f"Failed to update Task record in the database (task_id={task_id})"))
            return

    @classmethod
    def set_scheduled_task_time_interval(self, session: Session, task_id: str, start_time: int, end_time: int):
        data = session.query(TaskRecord).filter(TaskRecord.task_id == task_id).first()
        if not data:
            return False
        data.scheduled_task_interval_start_time = start_time
        data.scheduled_task_interval_end_time = end_time
        DbService.protected_commit(session)
        return True

    @classmethod
    def update_task_notes(self, session: Session, task_id: str, notes: str):
        data = session.query(TaskRecord).filter(TaskRecord.task_id == task_id).first()
        if not data:
            return False
        data.notes = notes
        DbService.protected_commit(session)
        return True

    @classmethod
    def update_apex_information_for_task(self, session: Session, task_id: str, apex_job_order_id: int, apex_audio_guid: str, apex_job_id: int, apex_job_name: str):
        data = session.query(TaskRecord).filter(TaskRecord.task_id == task_id).first()
        if not data:
            return False
        data.apex_job_order_id = apex_job_order_id
        data.apex_audio_guid = apex_audio_guid
        data.apex_job_id = apex_job_id
        data.apex_job_name = apex_job_name
        DbService.protected_commit(session)
        return True

    # Functions to "get" db entries
    @classmethod
    def get_task_record_by_task_id(self, session: Session, task_id: str) -> TaskRecord:
        return session.query(TaskRecord).filter(TaskRecord.task_id == task_id).first()

    @classmethod
    def get_all_tasks_for_customer_id(self, session: Session, customer_id: str) -> List[TaskRecord]:
        return session.query(TaskRecord).filter(TaskRecord.customer_id == customer_id).all()

    @classmethod
    def get_requested_payload_for_task_id(self, session: Session, task_id: str):
        log.info(f"Getting requested payload for task_id = {task_id}")
        return session.query(TaskRecord.requested_payload).filter(TaskRecord.task_id == task_id).first()

    # File-related DB-Service Methods (FileRecord, TRXFileRecord, TranscriptionConfigRecord, RelationshipRecord)
    # Functions to "create"/"add" db entries

    @classmethod
    def add_files_to_db(self, session: Session, task_id, creation_time, files_with_info_collection):
        successful_files = []

        for file_with_info in files_with_info_collection:
            file_status_class = file_with_info.file_status_class
            if file_with_info.file_info__stored:
                if file_with_info.file_info__accepted:
                    file_status = file_status_class.Audio_Uploaded.value
                    notes = ""
                    input_file_deleted = False
                    output_audio_file_location = file_with_info.file_info__output_audio_file_location
                else:
                    file_status = file_status_class.Rejected.value
                    notes = "This file was rejected because it was not a valid audio file."
                    input_file_deleted = True
                    output_audio_file_location = ""
            else:
                if file_with_info.file_info__accepted:
                    file_status = file_status_class.Storage_Failure.value
                    notes = "A storage error occurred while saving this file to the cloud."
                    input_file_deleted = True
                    output_audio_file_location = ""
                else:
                    file_status = file_status_class.Rejected.value
                    notes = "This file was rejected because it was not a valid audio file."
                    input_file_deleted = True
                    output_audio_file_location = ""
            try:
                file_with_info.file_record.task_id = task_id
                file_with_info.file_record.file_id = str(uuid.uuid4())
                file_with_info.file_record.input_file_deleted = input_file_deleted
                file_with_info.file_record.upload_time = creation_time
                file_with_info.file_record.current_status = file_status
                file_with_info.file_record.notes = notes
                file_with_info.file_record.output_file_uri_audio = output_audio_file_location
                file_with_info.file_record.output_file_deleted = False
                file_with_info.file_record.output_file_uri_audio_converted = file_with_info.file_info__converted_output_audio_file_location
            except Exception as e:
                log.error(str(e))
                log.error(f"Problem writing to file record of file={file_with_info.file_name}")
                log.warning("Moving on...")

            session.add(file_with_info.file_record)
            try:
                DbService.protected_commit(session)
                session.refresh(file_with_info.file_record)
                if file_status == file_status_class.Audio_Uploaded.value:
                    successful_files.append(file_with_info)
            except Exception as e:
                log.error(exception_message_gen(e, "Failed to create new file record"))
        return successful_files

    @classmethod
    def add_single_file_to_relationship_record(self, session: Session, task_id, file_relationship_info):
        file_record = RelationshipRecord(task_id=file_relationship_info.get("task_id"),
                                         trx_zip_file_id=file_relationship_info.get("trx_zip_file_id"),
                                         trx_zip_file_name=file_relationship_info.get("trx_zip_file_name"),
                                         open_format_file_id=file_relationship_info.get("open_format_file_id"),
                                         open_format_file_name=file_relationship_info.get("open_format_file_name"),
                                         sgmca_format_file_name=file_relationship_info.get("sgmca_format_file_name"),
                                         sgmca_format_file_id=file_relationship_info.get("sgmca_format_file_id"),
                                         input_file_name=file_relationship_info.get("input_file_name"),
                                         unique_id=file_relationship_info.get("unique_id")
                                         )
        session.add(file_record)
        try:
            DbService.protected_commit(session)
            session.refresh(file_record)
        except Exception as e:
            log.error(exception_message_gen(e, "Failed to create new file record"))
            return False
        return True

    # Functions to "update" db entries
    @classmethod
    def update_file_concat_order(self, session: Session, file_id, concat_order):
        try:
            log.info(
                f"Attempting to update concatenation order for file with file_id = {file_id} to file_concat_order = {concat_order}")
            data = session.query(FileRecord).filter(FileRecord.file_id == file_id).first()
            if not data:
                log.info(f"Cannot find a file in the 'files' table with file_id = {file_id}")
                return
            data.file_concat_order = int(concat_order)
            DbService.protected_commit(session)
            log.info(f"Successfully updated file record in the database.")
            return
        except Exception as e:
            log.error(exception_message_gen(e, "Failed to update file record in the database"))
            return

    @classmethod
    def update_transcription_time_offset(self, session: Session, file_id: str, time_offset: float):
        try:
            log.info(
                f"Attempting to update timestamps in transcript for file with file_id = {file_id} by transcription_time_offset = {time_offset} seconds")
            data = session.query(FileRecord).filter(FileRecord.file_id == file_id).first()
            if not data:
                log.info(f"Cannot find a file in the 'files' table with file_id = {file_id}")
                return
            data.transcription_time_offset = float(time_offset)
            DbService.protected_commit(session)
            log.info(f"Successfully updated file record in the database.")
            return
        except Exception as e:
            log.error(exception_message_gen(e, "Failed to update file record in the database"))
            return

    @classmethod
    def update_entry_as_deleted(self, session: Session, file_ids_list: list, files_type: int):
        if files_type not in [FileTypesEnum.input_file.value, FileTypesEnum.output_file.value, FileTypesEnum.trx_file.value]:
            return False
        if files_type == FileTypesEnum.input_file.value or files_type == FileTypesEnum.output_file.value:
            log.info(f'file IDs for deletion: {file_ids_list}')
            data = session.query(FileRecord).filter(FileRecord.file_id.in_(file_ids_list)).all()
            for item in data:
                if files_type == FileTypesEnum.input_file.value:
                    item.input_file_deleted = True
                    item.current_status = FileStatusEnum.Deleted.value
                else:
                    item.output_file_deleted = True
                    item.current_status = FileStatusEnum.Deleted.value
        if files_type == FileTypesEnum.trx_file.value:
            data = session.query(TRXFileRecord).filter(TRXFileRecord.file_id.in_(file_ids_list)).all()
            for item in data:
                item.input_file_deleted = True
        DbService.protected_commit(session)
        log.info(f'{len(file_ids_list)} files of a type {files_type} were marked as deleted')
        return True

    @classmethod
    def update_input_file_uri(self, session: Session, file_id: str, uri: str, file_record=FileRecord):
        try:
            log.info(
                f"Attempting to update the File with file_id = {file_id} to now have input_file_uri value of {uri}")
            data = session.query(file_record).filter(file_record.file_id == file_id).first()
            if not data:
                log.info(f"Cannot find a File in the database with file_id = {file_id}")
                return
            data.input_file_uri = uri
            DbService.protected_commit(session)
            log.info("Successfully updated File information")
            return
        except Exception as e:
            log.error(exception_message_gen(e, "Failed to update File record in the database"))
            return

    @classmethod
    def update_output_file_uri_audio_converted(self, session: Session, file_id: str, uri: str, file_record=FileRecord):
        try:
            log.info(
                f"Attempting to update the File with file_id = {file_id} to now have output_file_uri_audio_converted value of {uri}")
            data = session.query(file_record).filter(file_record.file_id == file_id).first()
            if not data:
                log.info(f"Cannot find a File in the database with file_id = {file_id}")
                return
            data.output_file_uri_audio_converted = uri
            DbService.protected_commit(session)
            log.info("Successfully updated File information")
            return
        except Exception as e:
            log.error(exception_message_gen(e, "Failed to update File record in the database"))
            return

    @classmethod
    def update_output_file_details(self, session: Session, updated_file_record: FileRecord):
        data = session.query(FileRecord).filter(FileRecord.file_id == updated_file_record.file_id).first()
        if not data:
            return False
        # TODO: Look into a more elegant way to set these values data = updated_file_record
        data.output_file_uri_audio_converted = updated_file_record.output_file_uri_audio_converted
        data.output_file_uri_plaintext = updated_file_record.output_file_uri_plaintext
        data.output_file_uri_json = updated_file_record.output_file_uri_json
        data.output_file_uri_json_encrypted = updated_file_record.output_file_uri_json_encrypted
        data.output_file_uri_crc = updated_file_record.output_file_uri_crc
        data.output_file_size_plaintext = updated_file_record.output_file_size_plaintext
        data.output_file_size_json = updated_file_record.output_file_size_json
        data.output_file_size_json_encrypted = updated_file_record.output_file_size_json_encrypted
        data.output_file_size_crc = updated_file_record.output_file_size_crc
        data.number_of_words_in_transcription = updated_file_record.number_of_words_in_transcription
        data.output_file_uri_json_audio_chunk_segments = updated_file_record.output_file_uri_json_audio_chunk_segments
        data.output_file_uri_json_encrypted_no_diarization = updated_file_record.output_file_uri_json_encrypted_no_diarization
        data.output_file_uri_plaintext_no_diarization = updated_file_record.output_file_uri_plaintext_no_diarization
        data.output_file_uri_crc_no_diarization = updated_file_record.output_file_uri_crc_no_diarization
        data.output_file_size_plaintext_no_diarization = updated_file_record.output_file_size_plaintext_no_diarization
        data.output_file_size_json_encrypted_no_diarization = updated_file_record.output_file_size_json_encrypted_no_diarization
        data.output_file_size_crc_no_diarization = updated_file_record.output_file_size_crc_no_diarization
        data.number_of_words_in_transcription_no_diarization = updated_file_record.number_of_words_in_transcription_no_diarization
        try:
            DbService.protected_commit(session)
            log.info(f"""Successfully stored the following details about transcription output files in File record with file_id = {data.file_id}:
                    output_file_uri_audio_converted = {updated_file_record.output_file_uri_audio_converted},
                    output_file_uri_plaintext = {updated_file_record.output_file_uri_plaintext},
                    output_file_uri_json = {updated_file_record.output_file_uri_json},
                    output_file_uri_json_encrypted = {updated_file_record.output_file_uri_json_encrypted},
                    output_file_uri_crc = {updated_file_record.output_file_uri_crc},
                    output_file_size_plaintext = {updated_file_record.output_file_size_plaintext},
                    output_file_size_json = {updated_file_record.output_file_size_json},
                    output_file_size_json_encrypted = {updated_file_record.output_file_size_json_encrypted},
                    output_file_size_crc = {updated_file_record.output_file_size_crc},
                    number_of_words_in_transcription = {updated_file_record.number_of_words_in_transcription},
                    output_file_uri_json_audio_chunk_segments = {updated_file_record.output_file_uri_json_audio_chunk_segments},
                    output_file_uri_plaintext_no_diarization = {updated_file_record.output_file_uri_plaintext_no_diarization}
                    output_file_uri_json_encrypted_no_diarization = {updated_file_record.output_file_uri_json_encrypted_no_diarization},
                    output_file_uri_crc_no_diarization = {updated_file_record.output_file_uri_crc_no_diarization},
                    output_file_size_plaintext_no_diarization = {updated_file_record.output_file_size_plaintext_no_diarization},
                    output_file_size_json_encrypted_no_diarization = {updated_file_record.output_file_size_json_encrypted_no_diarization},
                    output_file_size_crc_no_diarization = {updated_file_record.output_file_size_crc_no_diarization},
                    number_of_words_in_transcription_no_diarization = {updated_file_record.number_of_words_in_transcription_no_diarization}
                    """)
            return True
        except Exception as e:
            log.error(exception_message_gen(
                e, "An error occurred in storing transcription output file information in the database"))
            return False

    @classmethod
    def update_file_status(self, session: Session, file_id: str, status: int, file_record=FileRecord):
        try:
            log.info(f"Attempting to update the File with file_id = {file_id} to now have status value of {status}")
            data = session.query(file_record).filter(file_record.file_id == file_id).first()
            if not data:
                log.info(f"Cannot find a File in the database with file_id = {file_id}")
                return False
            data.current_status = status
            DbService.protected_commit(session)
            log.info("Successfully updated file information")
            return True
        except Exception as e:
            log.error(exception_message_gen(e, "Failed to update File record in the database"))
            return False

    @classmethod
    def update_output_file_download_timestamp(self, session: Session, file_id: str, output_file_download_timestamp: datetime):
        data = session.query(FileRecord).filter(FileRecord.file_id == file_id).first()
        if not data:
            return False
        data.output_file_download_timestamp = output_file_download_timestamp
        DbService.protected_commit(session)
        return True

    @classmethod
    def update_apex_job_file_id_for_file(self, session: Session, file_id: str, apex_job_file_id: int):
        data = session.query(FileRecord).filter(FileRecord.file_id == file_id).first()
        if not data:
            return False
        data.apex_job_file_id = apex_job_file_id
        DbService.protected_commit(session)
        return True

    @classmethod
    def update_file_notes(self, session: Session, file_id: str, notes: str):
        data = session.query(FileRecord).filter(FileRecord.file_id == file_id).first()
        if not data:
            return False
        data.notes = notes
        DbService.protected_commit(session)
        return True

    @classmethod
    def update_morpheus_job_id(self, session: Session, task_id: str, morpheus_job_id: int):
        data = session.query(TRXFileRecord).filter(TRXFileRecord.task_id == task_id).first()
        if not data:
            return False
        data.morpheus_job_id = morpheus_job_id
        DbService.protected_commit(session)
        return True

    # Functions to "get" db entries
    @classmethod
    def get_related_files_by_filetype(self, session: Session, task_id: str, grouping, filter_id=None, filter_id_type=None):
        if grouping == "sgmca":
            query_column = RelationshipRecord.sgmca_format_file_id
        elif grouping == "open":
            query_column = RelationshipRecord.open_format_file_id
        elif grouping == "input":
            query_column = RelationshipRecord.input_file_name
        if filter_id_type == "open" and filter_id:
            files_for_response = session.query(query_column).join(TRXFileRecord, TRXFileRecord.file_id == RelationshipRecord.trx_zip_file_id).filter(
                RelationshipRecord.task_id == task_id, RelationshipRecord.open_format_file_id == filter_id).group_by(query_column).all()
        else:
            files_for_response = session.query(query_column).join(TRXFileRecord, TRXFileRecord.file_id == RelationshipRecord.trx_zip_file_id).filter(
                RelationshipRecord.task_id == task_id).group_by(query_column).all()

        return files_for_response

    @classmethod
    def get_entries_for_deletion(self, session: Session, max_hours: int, status_to_delete: list, files_type: int) -> List:
        time_to_check = datetime.now(timezone.utc) - timedelta(hours=max_hours)
        if files_type == FileTypesEnum.input_file.value:
            '''
            we delete an input file when any of the following are true:
            1. it is older than the expiry threshold and has input_file_deleted == False
            2. it has a status that matches any of the ones in status_to_delete and has input_file_deleted == False
            '''
            files_to_delete = session.query(FileRecord).filter(and_(FileRecord.input_file_deleted == False, or_(
                FileRecord.current_status.in_(status_to_delete), FileRecord.upload_time < time_to_check))).all()
            files_list = [[item.file_id, item.input_file_uri, item.input_file_to_transcribe_uri]
                          for item in files_to_delete]
            log.info(f'files for deletion: {files_list}')
            log.info(f'{len(files_list)} files of a type {files_type} were found for deletion')
            return files_list
        if files_type == FileTypesEnum.output_file.value:
            '''
            We delete an output file when any of the following are true:
            1. It has an attempt record that indicates a successful attempt and that attepmt was done before the expiry threshold, and the file has output_file_deleted == False
            2. it has a status that matches any of the ones in status_to_delete and the file has output_file_deleted == False

            '''
            files_to_delete = session.query(FileRecord).join(AttemptRecord, and_(FileRecord.file_id == AttemptRecord.file_id, FileRecord.task_id == AttemptRecord.task_id)).filter(and_(
                FileRecord.output_file_deleted == False, or_(FileRecord.current_status.in_(status_to_delete), and_(AttemptRecord.is_successful == True, AttemptRecord.end_time < time_to_check)))).all()
            files_list = [[item.file_id,
                           item.output_file_uri_plaintext,
                           item.output_file_uri_json,
                           item.output_file_uri_json_encrypted,
                           item.output_file_uri_crc,
                           item.output_file_uri_audio,
                           item.output_file_uri_audio_converted,
                           item.output_file_uri_plaintext_no_diarization,
                           item.output_file_uri_json_encrypted_no_diarization,
                           item.output_file_uri_json_audio_chunk_segments,
                           item.output_file_uri_crc_no_diarization,
                           ] for item in files_to_delete]
            log.info(f'files for deletion: {files_list}')
            log.info(f'{len(files_list)} files of a type {files_type} were found for deletion')
            return files_list
        if files_type == FileTypesEnum.trx_file.value:
            '''
            We delete a TRX file when any of the following are true:
            1. it is older than the expiry threshold and has input_file_deleted == False
            2. it has a status that matches any of the ones in status_to_delete and has input_file_deleted == False
            '''
            files_to_delete = session.query(TRXFileRecord).filter(and_(TRXFileRecord.input_file_deleted == False, or_(
                TRXFileRecord.current_status.in_(status_to_delete), TRXFileRecord.upload_time < time_to_check))).all()
            files_list = [[item.file_id, item.input_file_uri] for item in files_to_delete]
            log.info(f'files for deletion: {files_list}')
            log.info(f'{len(files_list)} files of a type {files_type} were found for deletion')
            return files_list
        log.info(f'no files for deletion are found')
        return []

    @classmethod
    def get_file_records_for_task_id(self, session: Session, task_id: str, file_record=FileRecord) -> List:
        log.info(f"Getting file records for task_id = {task_id} (file record: {file_record})")
        return session.query(file_record).filter(file_record.task_id == task_id).all()

    @classmethod
    def get_related_file_record_ids_for_file_id(self, session: Session, file_id: str, query_file_type: str, filter_file_type: str) -> List:
        log.info(f"Getting related file records for file_id = {file_id}")
        if query_file_type == "sgmca":
            query_column = RelationshipRecord.sgmca_format_file_id
        if query_file_type == "open":
            query_column = RelationshipRecord.open_format_file_id
        if query_file_type == "trx":
            query_column = RelationshipRecord.trx_zip_file_id
        if filter_file_type == "sgmca":
            filter_column = RelationshipRecord.sgmca_format_file_id
        if filter_file_type == "open":
            filter_column = RelationshipRecord.open_format_file_id
        if filter_file_type == "trx":
            filter_column = RelationshipRecord.trx_zip_file_id
        # returns a list of records with only id's
        return session.query(query_column).filter(filter_column == file_id).group_by(query_column).all()

    @classmethod
    def get_file_record_for_file_id(self, session: Session, file_id: str, file_record=FileRecord):
        log.info(f"Getting file records for file_id = {file_id} (file record: {file_record})")
        return session.query(file_record).filter(file_record.file_id == file_id).first()

    @classmethod
    def get_file_record_for_output_path(self, session: Session, output_file_uri: str, file_record=FileRecord):
        log.info(f"Getting file records where output_file_uri_audio = {output_file_uri} (file record: {file_record})")
        return session.query(file_record).filter(file_record.output_file_uri_audio == output_file_uri).first()

    @classmethod
    def get_file_notes(self, session: Session, file_id: str):
        return session.query(FileRecord.notes).filter(FileRecord.file_id == file_id).first()

    # Error Record DB-Service Methods
    # Functions to "create"/"add" db entries

    @classmethod
    def create_error_record(self, session: Session, task_id):
        data = ErrorRecord(task_id=task_id,
                           error_id=str(uuid.uuid4()))
        session.add(data)
        try:
            DbService.protected_commit(session)
            session.refresh(data)
            log.info(f"""Added new Error Record to database with following information:
                        task_id = {task_id}"""
                     )
            return data
        except Exception as e:
            log.error(exception_message_gen(e, "Failed to create new Error Record"))
            return None

    @classmethod
    def add_error_to_db(self, session: Session, task_id, error_info):
        log.info(f"Attempting to add a new Error Record for task_id={task_id}")
        error_code = error_info.get("error_code", "UNK")
        if not error_code in ErrorCodesEnum._member_names_:
            error_code = "UNK"
        try:
            error_code_num = getattr(ErrorCodesEnum, error_code).value[0]
        except AttributeError:
            error_code = "UNK"
            error_code_num = getattr(ErrorCodesEnum, error_code).value[0]
        error_record = ErrorRecord(error_id=str(uuid.uuid4()),
                                   task_id=task_id,
                                   file_id=error_info.get("file_id", None),
                                   input_file_original_name=error_info.get("input_file_original_name", ""),
                                   error_code=error_code,
                                   error_code_num=error_code_num,
                                   error_message=error_info.get("error_message", ""),
                                   zip_file_error=error_info.get("zip_file_error", None),
                                   input_file_error=error_info.get("input_file_error", None)
                                   )
        session.add(error_record)
        try:
            DbService.protected_commit(session)
            session.refresh(error_record)
        except Exception as e:
            log.error(exception_message_gen(e, f"Failed to add new Error Record for task_id={task_id}"))
        return error_record

    # Functions to "get" db entries
    @classmethod
    def get_error_records_for_task_id(self, session: Session, task_id: str) -> List:
        return session.query(ErrorRecord).filter(ErrorRecord.task_id == task_id).all()

    @classmethod
    def get_error_records_for_file_id(self, session: Session, file_id: str) -> List:
        return session.query(ErrorRecord).filter(ErrorRecord.file_id == file_id).all()

    @classmethod
    # this is for files that don't have an associated file id, e.g. proprietary files
    def get_error_records_for_task_id_and_file_name(self, session: Session, task_id: str, file_name: str) -> List:
        return session.query(ErrorRecord).filter(
            and_(ErrorRecord.task_id == task_id, ErrorRecord.input_file_original_name == file_name)).all()

    @classmethod
    def get_error_records_for_task_id_and_file_id(self, session: Session, task_id: str, file_id: str) -> List:
        return session.query(ErrorRecord).filter(
            and_(ErrorRecord.task_id == task_id, ErrorRecord.file_id == file_id)).all()

    # Attempt Record DB-Service Methods
    # Functions to "create"/"add" db entries

    @classmethod
    def create_attempt_record(self, session: Session, task_id, file_id, start_time):
        attempt_id = str(uuid.uuid4())
        data = AttemptRecord(attempt_id=attempt_id,
                             task_id=task_id,
                             file_id=file_id,
                             start_time=start_time
                             )
        session.add(data)
        try:
            DbService.protected_commit(session)
            session.refresh(data)
            log.info(f"""Added new Attempt Record to database with following information:
                        attempt_id = {attempt_id},
                        task_id = {task_id},
                        file_id = {file_id},
                        start_time = {start_time}"""
                     )
            return data
        except Exception as e:
            log.error(exception_message_gen(e, "Failed to create new Attempt record"))
            return None

    # Functions to "update" db entries
    @classmethod
    def update_attempt_success_outcome(self, session: Session, attempt_id: str, is_successful: bool):
        data = session.query(AttemptRecord).filter(AttemptRecord.attempt_id == attempt_id).first()
        if not data:
            return False
        data.is_successful = is_successful
        DbService.protected_commit(session)
        return True

    @classmethod
    def update_attempt_end_time(self, session: Session, attempt_id: str, end_time: datetime):
        data = session.query(AttemptRecord).filter(AttemptRecord.attempt_id == attempt_id).first()
        if not data:
            return False
        data.end_time = end_time
        DbService.protected_commit(session)
        return True

    @classmethod
    def update_attempt_notes(self, session: Session, attempt_id: str, notes: str):
        data = session.query(AttemptRecord).filter(AttemptRecord.attempt_id == attempt_id).first()
        if not data:
            return False
        data.notes = notes
        DbService.protected_commit(session)
        return True

    # Functions to "get" db entries
    @classmethod
    def get_transcription_completion_time(self, session, file_id: str):
        try:
            attempt_record: AttemptRecord = session.query(AttemptRecord).filter(
                AttemptRecord.file_id == file_id, AttemptRecord.is_successful == True).first()
        except Exception as e:
            log.error(exception_message_gen(e, "Unable to get attempt record from the database."))
        if attempt_record and attempt_record.end_time:
            return attempt_record.end_time
        else:
            return None

    @classmethod
    def get_description_of_file_status(self, file_status_code: int, file_status_class=FileStatusEnum):
        return file_status_class(file_status_code).name

    @classmethod
    def is_pkc_on_denylist(self, session, pkc: str):
        try:
            found_denied_pkc: DeniedPKC = session.query(DeniedPKC).filter(DeniedPKC.denied_pkc == pkc).first()
            if found_denied_pkc:
                return True
            else:
                return False
        except Exception as e:
            log.error(f"Failure in querying DeniedPKC records with provided pkc {pkc}")
            log.error(str(e))


# Create Db if it does not exist
OrmBase.metadata.create_all(engine)
