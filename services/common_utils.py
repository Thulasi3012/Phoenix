import json

from config.config import AppConfig
from log.logger import getAppLogger
from services.db_service import DbService

from models.constants.payload_types import PayloadTypesEnum

app_config = AppConfig.get_config()
log = getAppLogger()


def compile_error_report(session, task_id, id_method, file_identifier):
    error_list = []
    error_records = []
    if id_method == "file_name":
        error_records = DbService.get_error_records_for_task_id_and_file_name(session, task_id, file_identifier)
    elif id_method == "file_id":
        error_records = DbService.get_error_records_for_task_id_and_file_id(session, task_id, file_identifier)
    for error in error_records:
        error_list.append({"errorCode": int(error.error_code_num), "errorMessage": str(error.error_message)})
    return error_list


def exception_message_gen(e: Exception, message_string=""):
    if message_string:
        return f"{message_string}\n{type(e).__name__}, {e.args}"
    return f"{type(e).__name__}, {e.args}"


def compose_ph_config(session, file_id):
    file_record = DbService.get_file_record_for_file_id(session, file_id)
    task_record = DbService.get_task_record_by_task_id(session, file_record.task_id)
    remote_channels = ""
    speaker_per_channel = ""
    if task_record.speaker_per_channel:
        speaker_per_channel = task_record.speaker_per_channel
    if task_record.remote_channels and not file_record.remote_speaker_config:
        remote_channels = task_record.remote_channels
    elif file_record.remote_speaker_config and not task_record.remote_channels:
        remote_speaker_config = json.loads(file_record.remote_speaker_config)
        remote_speaker_config_channel_list = [
            str(speaker_config.get("channel_number")) for speaker_config in remote_speaker_config
        ]
        remote_channels = ",".join(remote_speaker_config_channel_list)

    if task_record.requested_payload == PayloadTypesEnum.Payload_AudioPlainTextWithAndWithOutDiarizationEncrypted.value:
        ph_configs = [
            {
                "skip_qac": task_record.skip_qac, "skip_pp": task_record.skip_pp,
                "skip_speaker_id": task_record.skip_speaker_id, "remote_channels": remote_channels,
                "spk_per_channel": speaker_per_channel, "skip_diarization": False
            },
            {
                "skip_qac": task_record.skip_qac, "skip_pp": task_record.skip_pp,
                "skip_speaker_id": task_record.skip_speaker_id, "remote_channels": remote_channels,
                "spk_per_channel": speaker_per_channel, "skip_diarization": True
            },
        ]
    else:
        ph_config = {
            "skip_qac": task_record.skip_qac, "skip_pp": task_record.skip_pp,
            "skip_speaker_id": task_record.skip_speaker_id, "remote_channels": remote_channels,
            "spk_per_channel": speaker_per_channel}
        # parse the config and delete redundant values
        # TODO: re-work SKIP_QAC base on task_record fields instead of adding it and then poping it
        if (ph_config is not None) and ('skip_qac' in ph_config) and ('skip_pp' in ph_config) and (ph_config['skip_pp'] == True):
            ph_config.pop('skip_qac')
        ph_configs = [ph_config]

    return ph_configs
