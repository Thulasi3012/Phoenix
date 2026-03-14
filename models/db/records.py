from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text, Float, Enum
from models.db.orm_base import OrmBase
from config.config import AppConfig
import enum

app_config = AppConfig.get_config()


class ErrorSourceEnum(enum.Enum):
    trx = "trx"
    pod = "pod"
    unk = "unknown"


class TaskRecord(OrmBase):
    __tablename__ = 'tasks'
    __table_args__ = {'schema': app_config.azure_account_name}
    task_id = Column(String, primary_key=True, index=True, nullable=False)
    customer_id = Column(String, index=True, nullable=False)
    apex_job_order_id = Column(Integer, index=False, nullable=True)
    apex_audio_guid = Column(String, index=False, nullable=True)
    apex_job_id = Column(Integer, index=False, nullable=True)
    apex_job_name = Column(String, index=False, nullable=True)
    apex_token = Column(String, nullable=False)
    is_upload_acceptable = Column(Boolean, nullable=False)
    original_upload_file_name = Column(String, nullable=False)
    creation_time = Column(DateTime, index=True, nullable=False)
    skip_qac = Column(Boolean, index=True, nullable=False)
    skip_pp = Column(Boolean, index=True, nullable=False)
    skip_speaker_id = Column(Boolean, index=True, nullable=False)
    remote_channels = Column(String, index=True, nullable=False)
    speaker_per_channel = Column(String, index=True, nullable=True)
    requested_payload = Column(Integer, index=True, nullable=False)
    scheduled_task_interval_start_time = Column(DateTime, index=True, nullable=True)
    scheduled_task_interval_end_time = Column(DateTime, index=True, nullable=True)
    notes = Column(Text, nullable=True)


class FileRecord(OrmBase):
    __tablename__ = 'files'
    __table_args__ = {'schema': app_config.azure_account_name}
    file_id = Column(String, primary_key=True, index=True, nullable=False)
    task_id = Column(String, index=True, nullable=False)
    apex_job_file_id = Column(Integer, index=False, nullable=True)
    upload_time = Column(DateTime, index=True, nullable=False)
    input_file_original_name = Column(String, index=True, nullable=False)
    input_file_uri = Column(String, index=True, nullable=True)
    input_file_length = Column(Float, index=True, nullable=False)
    input_file_fingerprint_md5 = Column(Text, index=True, nullable=True)
    input_file_fingerprint_sha1 = Column(Text, index=True, nullable=True)
    input_file_original_number_of_channels = Column(Integer, index=True, nullable=False)
    input_file_original_sample_rate = Column(Integer, index=True, nullable=False)
    input_file_original_bit_rate = Column(Integer, index=True, nullable=False)
    input_file_original_encoding = Column(String, index=True, nullable=False)
    input_file_size = Column(Float, index=True, nullable=False)
    input_file_to_transcribe_uri = Column(String, index=True, nullable=True)
    output_file_uri_audio = Column(String, index=True, nullable=True)
    output_file_uri_audio_converted = Column(String, index=True, nullable=True)
    output_file_uri_plaintext = Column(String, index=True, nullable=True)
    output_file_uri_json = Column(String, index=True, nullable=True)
    output_file_uri_json_encrypted = Column(String, index=True, nullable=True)
    output_file_uri_crc = Column(String, index=True, nullable=True)
    output_file_size_plaintext = Column(Float, index=True, nullable=True)
    output_file_size_json = Column(Float, index=True, nullable=True)
    output_file_size_json_encrypted = Column(Float, index=True, nullable=True)
    output_file_size_crc = Column(Float, index=True, nullable=True)
    number_of_words_in_transcription = Column(Integer, index=True, nullable=True)
    output_file_uri_plaintext_no_diarization = Column(String, index=True, nullable=True)
    output_file_uri_json_encrypted_no_diarization = Column(String, index=True, nullable=True)
    output_file_uri_json_audio_chunk_segments = Column(String, index=True, nullable=True)
    output_file_uri_crc_no_diarization = Column(String, index=True, nullable=True)
    output_file_size_plaintext_no_diarization = Column(Float, index=True, nullable=True)
    output_file_size_json_encrypted_no_diarization = Column(Float, index=True, nullable=True)
    output_file_size_crc_no_diarization = Column(Float, index=True, nullable=True)
    number_of_words_in_transcription_no_diarization = Column(Integer, index=True, nullable=True)
    output_file_download_timestamp = Column(DateTime, index=True, nullable=True)
    current_status = Column(Integer, index=True, nullable=False)
    input_file_deleted = Column(Boolean, index=True, nullable=True)
    output_file_deleted = Column(Boolean, index=True, nullable=True)
    remote_speaker_config = Column(String, index=True, nullable=True)
    file_concat_order = Column(Integer, index=True, nullable=True)
    transcription_time_offset = Column(Float, index=True, nullable=True)
    notes = Column(Text, nullable=True)


class AttemptRecord(OrmBase):
    __tablename__ = 'attempts'
    __table_args__ = {'schema': app_config.azure_account_name}
    attempt_id = Column(String, primary_key=True, index=True, nullable=False)
    task_id = Column(String, index=True, nullable=False)
    file_id = Column(String, index=True, nullable=False)
    start_time = Column(DateTime, index=True, nullable=False)
    end_time = Column(DateTime, index=True, nullable=True)
    is_successful = Column(Boolean, index=True, nullable=True)
    notes = Column(Text, index=False, nullable=True)


class TRXFileRecord(OrmBase):
    __tablename__ = 'trx_files'
    __table_args__ = {'schema': app_config.azure_account_name}
    file_id = Column(String, primary_key=True, index=True, nullable=False)
    task_id = Column(String, index=True, nullable=False)
    input_file_original_name = Column(String, index=True, nullable=False)
    input_file_uri = Column(String, index=True, nullable=False)
    input_file_size = Column(Float, index=True, nullable=False)
    morpheus_job_id = Column(Integer, index=True, nullable=False)
    input_file_deleted = Column(Boolean, index=True, nullable=True)
    upload_time = Column(DateTime, index=True, nullable=False)
    trx_file_converted_timestamp = Column(DateTime, index=True, nullable=True)
    current_status = Column(Integer, index=True, nullable=False)
    notes = Column(Text, index=False, nullable=True)


class DeniedPKC(OrmBase):
    __tablename__ = 'pkc_denylist'
    __table_args__ = {'schema': "pkc_access_control"}
    denied_pkc = Column(String, primary_key=True, index=True, nullable=False)


class DenylistUser(OrmBase):
    __tablename__ = 'users'
    __table_args__ = {'schema': "pkc_access_control"}
    username = Column(String, primary_key=True, index=True, nullable=False)
    password_hash = Column(String, index=True, nullable=False)


class ErrorRecord(OrmBase):
    __tablename__ = 'file_errors'
    __table_args__ = {'schema': app_config.azure_account_name}
    error_id = Column(String, index=True, primary_key=True, nullable=False)
    task_id = Column(String, index=True, nullable=False)
    file_id = Column(String, index=True, nullable=True)
    input_file_original_name = Column(String, index=True, nullable=True)
    error_code = Column(String, index=True, nullable=True)
    error_code_num = Column(Integer, index=True, nullable=True)
    error_message = Column(Text, index=False, nullable=True)
    zip_file_error = Column(Boolean, index=True, nullable=True)
    input_file_error = Column(Boolean, index=True, nullable=True)
    notes = Column(Text, index=False, nullable=True)


class RelationshipRecord(OrmBase):
    __tablename__ = 'file_relationships'
    __table_args__ = {'schema': app_config.azure_account_name}
    task_id = Column(String, index=True, nullable=False)
    trx_zip_file_name = Column(String, index=True, nullable=True)
    trx_zip_file_id = Column(String, index=True, nullable=True)
    open_format_file_name = Column(String, index=True, nullable=True)
    open_format_file_id = Column(String, index=True, nullable=True)
    sgmca_format_file_name = Column(String, index=True, nullable=True)
    sgmca_format_file_id = Column(String, index=True, nullable=True)
    input_file_name = Column(String, index=True, nullable=True)
    unique_id = Column(String, index=True, primary_key=True, nullable=False)
