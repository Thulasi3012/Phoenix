from datetime import datetime, timezone
import shutil
import tempfile
import zipfile
from fastapi import UploadFile
from config.config import AppConfig
from log.logger import getAppLogger
import fsspec
import os
import os.path
import ffmpeg
import re
from models.db.records import FileRecord
from models.constants.file_types import FileTypesEnum
from models.constants.file_format_types import FileFormatType, FileFormatCaseTestifyZip, FileFormatSgmca, get_file_system_and_base_paths
from pathlib import Path
from typing import List
from services.common_utils import exception_message_gen
from models.constants.payload_types import PayloadTypesEnum


app_config = AppConfig.get_config()
log = getAppLogger()


class FileService:

    @classmethod
    def store_audio_files(self, filedata, filename, file_format_type=None,
                          is_paylod_type_with_and_without_diarization=False):
        uploaded_file_list = []
        filename = re.sub('[^A-Za-z0-9\.\-_]+', '', filename)
        if not filename:
            log.error(
                f"The audio file with name {filename} could not be stored due to no valid characters in the file name")
            return []
        file_basename, file_extension = os.path.splitext(filename)
        temporary_file = tempfile.NamedTemporaryFile(suffix=file_extension, prefix=file_basename, delete=False).name
        path_to_temporary_file = os.path.abspath(temporary_file)
        try:
            with open(path_to_temporary_file, 'wb') as file_buffer:
                file_buffer.write(filedata)
        except Exception as e:
            log.error(exception_message_gen(
                e, f"An error occurred while writing the incoming file to disk (file name={filename})"))
            return None
        if file_format_type == FileFormatCaseTestifyZip:
            incoming_file_with_type = FileFormatCaseTestifyZip(filename)
        else:
            incoming_file_with_type = FileFormatType(filename).get_file_type(
                is_paylod_type_with_and_without_diarization=is_paylod_type_with_and_without_diarization)
        incoming_file_with_type.storage_successful = False
        incoming_file_with_type.path_to_temporary_file = path_to_temporary_file
        try:
            uploaded_file_list = incoming_file_with_type.store_audio_file()
        except Exception as e:
            log.error(exception_message_gen(e))
            log.error("Encountered an error saving files into the cloud")

        for uploaded_file in uploaded_file_list:
            if os.path.isfile(uploaded_file.path_to_temporary_file):
                try:
                    Path(uploaded_file.path_to_temporary_file).unlink(missing_ok=True)
                    log.info(f"-- Deleted {uploaded_file.path_to_temporary_file}")
                except Exception as e:
                    log.error(exception_message_gen(
                        e, f"Failed to delete temporary file {uploaded_file.path_to_temporary_file}"))
        Path(incoming_file_with_type.path_to_temporary_file).unlink(missing_ok=True)
        log.info(f"-- Deleted {incoming_file_with_type.path_to_temporary_file}")
        return uploaded_file_list

    @classmethod
    def delete_old_files(self, files_list, files_type):
        if files_type == FileTypesEnum.trx_file.value:
            file_system, input_path, output_path = get_file_system_and_base_paths(app_config.morpheus_azure_blob_connection_string,
                                                                                  specified_input_container=app_config.morpheus_azure_container_name,
                                                                                  specified_output_container=app_config.morpheus_azure_container_name)
        else:
            file_system, input_path, output_path = get_file_system_and_base_paths()
        n = 0
        for i in range(len(files_list)):
            for j in range(1, len(files_list[i])):
                try:
                    print(f'file to delete: {files_list[i][j]}', flush=True)
                    file_system.rm(files_list[i][j])
                    print(f'file deleted: {files_list[i][j]}', flush=True)
                except Exception as e:
                    print(f'file is not deleted: {files_list[i][j]}', flush=True)
            files_list[i].append(True)
            n += 1
        log.info(f'{n} files were deleted')
        return files_list

    @classmethod
    def stage_local_copy_of_file(self, location_of_file):
        if app_config.files_system_type == "file":
            return location_of_file
        else:
            return FileService.fetch_file_from_azure(location_of_file)

    @classmethod
    def fetch_file_from_azure(self, azure_location_of_file, connection_string_source=app_config.azure_blob_connection_string):
        local_fs = fsspec.filesystem("file")
        azure_fs = fsspec.filesystem("abfs", connection_string=connection_string_source)
        local_location_of_file = f"../data/{azure_location_of_file}"
        log.info(f"Attempting to download the following file from Azure: {azure_location_of_file}")

        # if the local folder doesn't exist, create it
        _, name_of_file = os.path.split(local_location_of_file)
        local_folder = local_location_of_file.replace(f"/{name_of_file}", "")
        if not local_fs.exists(local_folder):
            local_fs.mkdir(local_folder)
            log.info(f"Created folder on local disk in the following location: {local_folder}")

        try:
            with local_fs.open(local_location_of_file, mode='wb+') as local_file:
                with azure_fs.open(azure_location_of_file, mode='rb') as azure_file:
                    shutil.copyfileobj(azure_file, local_file)
        except Exception as e:
            log.error(exception_message_gen(e, "Download from Azure failed, with following exception"))
            return None

        log.info(f"Successfully downloaded file from Azure to the following location: {local_location_of_file}")
        return local_location_of_file

    @classmethod
    def store_transcription_file_wrapper(self, filename: str, in_data: bytes, file_label: str):
        file_location = FileService.store_transcription_file(filename, in_data)
        if file_location:
            log.info(
                f"Successfully stored {file_label} transcription file at the following location in Azure: {file_location}")
        else:
            log.error(f"{file_label} transcription file was not stored in Azure")
        return file_location

    @classmethod
    def store_transcription_file(self, file_name: str, incoming_bytes: bytes) -> str:
        file_system, input_path, output_path = get_file_system_and_base_paths()
        dt = datetime.now(timezone.utc)
        temporary_file = tempfile.NamedTemporaryFile(mode='wb', delete=False)

        try:
            with open(temporary_file.name, mode='wb') as file_buffer:
                file_buffer.write(incoming_bytes)
            output_path += '/' + f'{dt.year}/{dt.month}/{dt.day}'
            if not file_system.exists(output_path):
                file_system.mkdir(output_path)
            uploaded_file_location = output_path + '/' + file_name
            file_system.upload(temporary_file.name, uploaded_file_location, overwrite=True)
        except Exception as e:
            log.error(f"There was a problem storing the following transcription file: {file_name}")
            log.error(str(e))
            uploaded_file_location = None
        finally:
            Path(temporary_file.name).unlink(missing_ok=True)
            log.info(f"-- Deleted {temporary_file.name}")
        return uploaded_file_location

    @classmethod
    def stage_local_zip_destination(self, local_zip_file_location):
        local_fs = fsspec.filesystem("file")
        _, name_of_file = os.path.split(local_zip_file_location)
        zip_folder_name, _ = os.path.splitext(name_of_file)
        zip_destination = local_zip_file_location.replace(f"/{name_of_file}", zip_folder_name)
        if not local_fs.exists(zip_destination):
            local_fs.mkdir(zip_destination)
        return zip_destination

    @classmethod
    def stage_local_empty_zip_file(self, task_id):
        local_location_of_file = f"../data/output/{task_id}.zip"
        empty_zip_data = b'PK\x05\x06\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00'
        with open(local_location_of_file, 'wb') as zip:
            zip.write(empty_zip_data)
        return local_location_of_file

    @classmethod
    def delete_local_file(self, local_location_of_file):
        local_fs = fsspec.filesystem("file")
        log.info(f"Attempting to delete the following file from local disk: {local_location_of_file}")
        if not local_fs.isfile(local_location_of_file):
            log.info(f"Could not find file in the local disk at the following location: {local_location_of_file}")
            return

        local_fs.delete(local_location_of_file)
        log.info(f"Deleted the following local file: {local_location_of_file}")

        # if the folder of this file is empty, delete it too
        _, name_of_file = os.path.split(local_location_of_file)
        folder_location = local_location_of_file.replace(f"/{name_of_file}", "")
        if not local_fs.listdir(folder_location):
            local_fs.rmdir(folder_location)
            log.info(f"Deleted the following local folder because it is empty: {folder_location}")

    @classmethod
    def rename_local_file(self, file_location, new_file_name_without_extension):
        local_fs = fsspec.filesystem("file")
        log.info(f"Attempting to rename the following file from local disk: {file_location}")
        if not local_fs.isfile(file_location):
            log.info(f"Could not find file in the local disk at the following location: {file_location}")
            return None
        _, old_file_name = os.path.split(file_location)
        old_file_name_without_extension, _ = os.path.splitext(old_file_name)
        if ".crc" in old_file_name_without_extension:
            new_file_name_without_extension = f"{new_file_name_without_extension}.crc"
        new_file_location = file_location.replace(old_file_name_without_extension, new_file_name_without_extension)
        local_fs.rename(file_location, new_file_location)
        log.info(f"Successfully renamed file to {new_file_location}")
        return new_file_location

    @classmethod
    def prepare_zip_payload(self,
                            task_id: str,
                            file_locations,
                            include_plaintext: bool,
                            include_unencrypted_json: bool,
                            include_encrypted_json: bool,
                            include_crc: bool,
                            include_original_audio: bool,
                            include_converted_audio: bool,
                            include_plaintext_no_diarization=False,
                            include_encrypted_json_no_diarization=False,
                            include_crc_no_diarization=False,
                            include_audio_chunk_segments=False,
                            ):
        output_zip_file_location = FileService.stage_local_empty_zip_file(task_id)
        with zipfile.ZipFile(output_zip_file_location, 'a') as zip_file:
            for file_info in file_locations:
                outgoing_file_name = FileService.get_outgoing_file_name(file_info)
                if include_plaintext:
                    FileService.add_to_output_zip_file(zip_file, file_info, outgoing_file_name, "text_file_location")
                if include_encrypted_json:
                    FileService.add_to_output_zip_file(
                        zip_file, file_info, outgoing_file_name, "encrypted_json_file_location")
                if include_unencrypted_json:
                    FileService.add_to_output_zip_file(zip_file, file_info, outgoing_file_name, "json_file_location")
                if include_crc:
                    FileService.add_to_output_zip_file(zip_file, file_info, outgoing_file_name, "crc_file_location")
                if include_original_audio:
                    FileService.add_to_output_zip_file(
                        zip_file, file_info, outgoing_file_name, "output_audio_file_location")
                if include_converted_audio:
                    FileService.add_to_output_zip_file(
                        zip_file, file_info, outgoing_file_name, "output_audio_file_converted_location")
                if include_plaintext_no_diarization:
                    FileService.add_to_output_zip_file(
                        zip_file, file_info, outgoing_file_name+"_no_diarization", "text_file_location_no_diarization")
                if include_crc_no_diarization:
                    FileService.add_to_output_zip_file(
                        zip_file, file_info, outgoing_file_name+"_no_diarization", "crc_file_location_no_diarization")
                if include_encrypted_json_no_diarization:
                    FileService.add_to_output_zip_file(
                        zip_file, file_info, outgoing_file_name+"_no_diarization", "encrypted_json_file_location_no_diarization")
                if include_audio_chunk_segments:
                    FileService.add_to_output_zip_file(
                        zip_file, file_info, outgoing_file_name+"_audio_chunk_segments", "audio_chunk_segment")
        return output_zip_file_location

    @classmethod
    def get_outgoing_file_name(self, file_info):
        incoming_file_name = file_info["original_audio_file_name"]
        outgoing_file_name, _ = os.path.splitext(incoming_file_name)
        return outgoing_file_name

    @classmethod
    def add_to_output_zip_file(self, zip_file, file_info, outgoing_file_name, output_file_location_key):
        local_file_location = FileService.stage_local_copy_of_file(file_info[output_file_location_key])
        local_file_location = FileService.rename_local_file(local_file_location, outgoing_file_name)
        zip_file.write(str(local_file_location), os.path.basename(str(local_file_location)))
        FileService.delete_local_file(local_file_location)

    @classmethod
    def check_if_video_stream_exists(self, local_path_to_file):
        if str(local_path_to_file).endswith(".sgmca"):
            return False
        try:
            ffprobe_info = ffmpeg.probe(local_path_to_file)
            log.info(ffprobe_info)
        except Exception as e:
            log.error("An error occurred while using FFPROBE on the incoming file.")
            log.error(str(e))
            return False

        video_stream_detected = False

        for i, x in enumerate(ffprobe_info["streams"]):
            if ffprobe_info["streams"][i]["codec_type"] == "video":
                video_stream_detected = True

        return video_stream_detected

    @classmethod
    def remove_video_stream(self, local_path_to_file):
        _, file_extension = os.path.splitext(local_path_to_file)
        new_path = local_path_to_file.replace(file_extension, "_no_video" + file_extension)
        try:
            os.system(f"ffmpeg -nostats -loglevel 0 -i {local_path_to_file} -vn {new_path}")
        except Exception as e:
            log.error("An error occurred while removing the video stream from the file.")
            log.error(str(e))

        os.remove(local_path_to_file)
        os.rename(new_path, local_path_to_file)
        return

    @classmethod
    def process_opus_files(self, file_record: FileRecord):
        pass

    @classmethod
    def process_sgmca_files(self, file_record: FileRecord):
        pass
