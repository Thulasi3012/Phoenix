import os
from log.logger import getAppLogger
import tempfile
import zipfile
import re
from config.config import AppConfig
from models.constants.file_status import FileStatusEnum, TRXFileStatusEnum
from models.constants.error_codes import ErrorCodesEnum
from models.constants.payload_types import PayloadTypesEnum
from models.db.records import FileRecord, TRXFileRecord
from datetime import datetime, timezone
import uuid
import fsspec
import ffmpeg
from pathlib import Path
import hashlib
from services.common_utils import exception_message_gen
from typing import List
import json

app_config = AppConfig.get_config()
log = getAppLogger()
ffprobe_format_magic_number = 25


def get_file_system_and_base_paths(connection_string_source=app_config.azure_blob_connection_string,
                                   specified_input_container=app_config.azure_input_container,
                                   specified_output_container=app_config.azure_output_container):
    if app_config.files_system_type == "abfs":
        file_system = fsspec.filesystem("abfs", connection_string=connection_string_source)
        input_path = specified_input_container
        output_path = specified_output_container
    else:
        # testing purposes only ...
        file_system = fsspec.filesystem("file")
        input_path = app_config.input_folder
        output_path = app_config.output_folder
    return file_system, input_path, output_path


def get_md5_fingerprint(location_of_file):
    with open(location_of_file, 'rb') as audio_file:
        file_hash = hashlib.md5()
        while buffer := audio_file.read(8192):
            file_hash.update(buffer)
    return file_hash.hexdigest()


def get_sha1_fingerprint(location_of_file):
    with open(location_of_file, 'rb') as audio_file:
        file_hash = hashlib.sha1()
        while buffer := audio_file.read(8192):
            file_hash.update(buffer)
    return file_hash.hexdigest()


class FileFormatType:
    def __init__(self, file_name):
        self.file_name = file_name
        self.extension_type_mapping = {
            ".sgmca": FileFormatSgmca,
            ".dcr": FileFormatTrx,
            ".trm": FileFormatTrx,
            ".trs": FileFormatTrx,
            ".fls": FileFormatTrx,
            ".csx": FileFormatTrx,
            ".zip": FileFormatZip,
            ".opus": FileFormatOpus,
            ".m4a": FileFormatOpen,
            ".mp4": FileFormatOpen,
            ".mp3": FileFormatOpen,
            ".wav": FileFormatOpen,
            ".aac": FileFormatOpen,
            ".flac": FileFormatOpen,
            ".ogg": FileFormatOpen,
            ".wma": FileFormatOpen,
        }

    def get_file_type(self, is_paylod_type_with_and_without_diarization=False):
        _, file_extension = os.path.splitext(self.file_name)
        file_extension = file_extension.lower()
        if not file_extension:
            return FileFormatAny(self.file_name)
        file_type = self.extension_type_mapping.get(file_extension, None)
        if not file_type:
            return FileFormatAny(self.file_name)
        if is_paylod_type_with_and_without_diarization:
            return file_type(
                self.file_name,
                is_paylod_type_with_and_without_diarization=is_paylod_type_with_and_without_diarization
            )
        return file_type(self.file_name)


class FileFormatAny:
    def __init__(self,
                 file_name,
                 path_to_temporary_file="",
                 is_paylod_type_with_and_without_diarization=False):
        self.file_name = file_name
        self.path_to_temporary_file = path_to_temporary_file
        self.path_to_converted_file = ""
        self.storage_successful = False
        self.file_info__location = ""
        self.file_info__start_time = None
        self.file_info__end_time = None
        self.file_info__accepted = False
        self.file_info__bit_rate = 0
        self.file_info__file_name = self.file_name
        self.file_info__fingerprint_md5 = None
        self.file_info__fingerprint_sha1 = None
        self.file_info__format_score = 0
        self.file_info__length = 0
        self.file_info__original_encoding = ""
        self.file_info__original_number_of_channels = 0
        self.file_info__output_audio_file_location = ""
        self.file_info__converted_output_audio_file_location = ""
        self.file_info__sample_rate = 0
        self.file_info__size = 0
        self.file_info__stored = False
        self.file_info__uri = ""
        self.file_info__file_to_transcribe_uri = ""
        self.file_info__with_and_without_diarization = False
        self.file_status_class = FileStatusEnum
        self.file_record = FileRecord()
        self.time_offset = 0
        self.file_order = 0
        self.convert_to_format = ""
        self.file_errors = []
        self.file_info__remote_speaker_config = ""
        self.is_paylod_type_with_and_without_diarization = is_paylod_type_with_and_without_diarization

    def get_file_system_and_base_paths(self):
        return get_file_system_and_base_paths()

    def create_filesystem_paths(self):
        dt = datetime.now(timezone.utc)
        file_system, input_path, output_path = self.get_file_system_and_base_paths()
        input_path += '/' + f'{dt.year}/{dt.month}/{dt.day}'
        output_path += '/' + f'{dt.year}/{dt.month}/{dt.day}'
        if not file_system.exists(input_path):
            file_system.mkdir(input_path)
        if not file_system.exists(output_path):
            file_system.mkdir(output_path)
        return file_system, input_path, output_path

    def store_audio_file(self) -> List:
        file_name = re.sub('[^A-Za-z0-9\.\-_]+', '', self.file_name)
        if not file_name:
            log.error(
                f"The audio file with name {file_name} could not be stored due to no valid characters in the file name")
            return None
        file_system, input_path, output_path = self.create_filesystem_paths()
        unique_string = str(uuid.uuid4())
        self.file_info__uri = os.path.join(input_path, f'{unique_string}_{file_name}')
        if self.path_to_temporary_file:
            self.path_to_temporary_file = os.path.abspath(self.path_to_temporary_file)
        else:
            log.error(
                f"Trying to set the temp file path for file {self.file_name} to an empty value. This will break storage attempts down the line.")
            self.storage_successful = False
        self.file_info__output_audio_file_location = os.path.join(output_path, f'{unique_string}_{file_name}')
        self.file_info__size = os.path.getsize(self.path_to_temporary_file)
        try:
            file_system.upload(self.path_to_temporary_file, self.file_info__uri)
            log.info(f"file_system.upload({self.path_to_temporary_file}, {self.file_info__uri})")
            self.storage_successful = True
            self.file_info__file_to_transcribe_uri = self.file_info__uri
        except Exception as e:
            log.error(exception_message_gen(e, "Upload to Azure blob storage failed."))
            log.error(f"File: {self.path_to_temporary_file} \
                        Target location (input audio file): {self.file_info__uri}")
            self.storage_successful = False
        try:
            file_system.upload(self.path_to_temporary_file, self.file_info__output_audio_file_location)
            log.info(f"file_system.upload({self.path_to_temporary_file}, {self.file_info__output_audio_file_location})")
            self.storage_successful = True
        except Exception as e:
            log.error(exception_message_gen(e, "Upload to Azure blob storage failed."))
            log.error(f"File: {self.path_to_temporary_file} \
                        Target location (output audio file): {self.file_info__uri}")
            self.storage_successful = False
        finally:
            self.get_file_with_record_attributes()

            if not self.file_info__accepted:
                if file_system.exists(self.file_info__uri):
                    try:
                        log.info(f"File {self.file_info__uri} is invalid for transcription. It will be removed from Azure.")
                        file_system.rm(self.file_info__uri)
                    except Exception as e:
                        log.error(exception_message_gen(
                            e, f"File {self.file_info__uri} is invalid for transcription. File exists in Azure. Attempted to delete it from Azure but failed."))
                else:
                    log.error(
                        f"File {self.file_info__uri} is invalid for transcription. Attempted to delete it from Azure but failed to find it.")
                if file_system.exists(self.file_info__output_audio_file_location):
                    try:
                        log.info(
                            f"File {self.file_info__output_audio_file_location} is invalid for transcription. It will be removed from Azure.")
                        file_system.rm(self.file_info__output_audio_file_location)
                    except Exception as e:
                        log.error(exception_message_gen(
                            e, f"File {self.file_info__output_audio_file_location} is invalid for transcription. File exists in Azure. Attempted to delete it from Azure but failed."))
                else:
                    log.error(
                        f"File {self.file_info__output_audio_file_location} is invalid for transcription. Attempted to delete it from Azure but failed to find it.")
                self.file_info__uri = ""
                self.file_info__file_to_transcribe_uri = ""
                self.file_info__output_audio_file_location = ""
                self.file_info__stored = False
                if type(self) is FileFormatAny:
                    try:
                        Path(self.path_to_temporary_file).unlink(missing_ok=True)
                        log.info(f"-- Deleted {self.path_to_temporary_file}")
                    except Exception as e:
                        log.error(exception_message_gen(
                            e, f"Failed to delete temporary file {self.path_to_temporary_file}"))
            elif self.storage_successful:
                self.file_info__stored = True
                self.file_info__fingerprint_md5 = get_md5_fingerprint(self.path_to_temporary_file)
                self.file_info__fingerprint_sha1 = get_sha1_fingerprint(self.path_to_temporary_file)
                self.file_record.input_file_fingerprint_md5 = self.file_info__fingerprint_md5
                self.file_record.input_file_fingerprint_sha1 = self.file_info__fingerprint_sha1
            else:
                self.file_info__stored = False
        return [self]

    def get_file_with_record_attributes(self):
        log.info(f"Will not run FFMPEG on file {self.file_name} since it's not an open format audio file")
        log.info("Returning basic file info.")
        self.file_record.input_file_original_name = self.file_info__file_name
        self.file_record.input_file_uri = self.file_info__uri
        self.file_record.input_file_to_transcribe_uri = self.file_info__file_to_transcribe_uri
        self.file_record.input_file_length = float(self.file_info__length)
        self.file_record.input_file_original_number_of_channels = int(self.file_info__original_number_of_channels)
        self.file_record.input_file_original_sample_rate = int(self.file_info__sample_rate)
        self.file_record.input_file_original_bit_rate = int(self.file_info__bit_rate)
        self.file_record.input_file_original_encoding = self.file_info__original_encoding
        self.file_record.input_file_size = int(self.file_info__size)
        self.file_record.output_file_uri_audio = self.file_info__output_audio_file_location
        self.file_record.output_file_uri_audio_converted = self.file_info__converted_output_audio_file_location
        self.file_record.output_file_deleted = False
        self.file_record.remote_speaker_config = self.file_info__remote_speaker_config

    def populate_file_attribute_info_from_record(self, file_record):
        log.info(f"Will not run FFMPEG on file {self.file_name} since it's not an open format audio file")
        log.info("Returning basic file info.")
        self.file_info__file_name = file_record.input_file_original_name
        self.file_info__uri = file_record.input_file_uri
        self.file_info__file_to_transcribe_uri = file_record.input_file_to_transcribe_uri
        self.file_info__length = float(file_record.input_file_length)
        self.file_info__original_number_of_channels = int(file_record.input_file_original_number_of_channels)
        self.file_info__sample_rate = int(file_record.input_file_original_sample_rate)
        self.file_info__bit_rate = int(file_record.input_file_original_bit_rate)
        self.file_info__original_encoding = file_record.input_file_original_encoding
        self.file_info__size = int(file_record.input_file_size)
        self.file_info__output_audio_file_location = file_record.output_file_uri_audio
        self.file_info__converted_output_audio_file_location = file_record.output_file_uri_audio_converted
        self.file_record.output_file_deleted = False


class FileFormatZip(FileFormatAny):
    """
    When user submits a .zip file, it is stored like any other file.
    However, in addition to the .zip file itself, we need to store each of the files it contains.
    This requires an extension of the method store_audio_file
    (Note that when at least one of the files in the .zip is a TRX file, none of the files in it get stored
    and the .zip goes to TRX's API)
    """

    def store_audio_file(self) -> List:

        # Store the .zip component files (unless TRX)
        files_to_store = []
        path = os.path.join(app_config.input_folder, 'zip')
        if not os.path.exists(path):
            os.makedirs(path)
        self.path_to_temporary_file = os.path.abspath(self.path_to_temporary_file)
        remote_speaker_config = ""
        with zipfile.ZipFile(self.path_to_temporary_file, 'r') as zip_file:
            if not zip_file.infolist():
                log.error(f"Zip file {self.path_to_temporary_file} is empty. Exiting now.")
                self.file_errors.append(ErrorCodesEnum.ERR_EMPTY_ZIP_FILE)
                return [self]
            # if the zip file is from CaseTestify, ensure that it has only one audio file and one json file
            if isinstance(self, FileFormatCaseTestifyZip):
                audio_file_count = 0
                json_file_count = 0
                for member in zip_file.infolist():
                    if member.filename.endswith(".opus"):
                        audio_file_count += 1
                    elif member.filename.endswith(".json"):
                        json_file_count += 1
                if audio_file_count > 1 or json_file_count > 1:
                    if audio_file_count > 1:
                        log.error("More than one Opus file found in ZIP file")
                    if json_file_count > 1:
                        log.error("More than one JSON file found in ZIP file.")
                    self.file_errors.append(ErrorCodesEnum.ERR_INPUT_TOO_MANY_FILES)
                    return [self]
                if audio_file_count == 0 or json_file_count == 0:
                    if audio_file_count == 0:
                        log.error("No Opus audio file found in the input ZIP")
                    if json_file_count == 0:
                        log.error("No JSON file found in the input ZIP")
                    self.file_errors.append(ErrorCodesEnum.ERR_INPUT_FILE_ERROR)
                    return [self]
            for member in zip_file.infolist():
                member_file_type = FileFormatType(member.filename).get_file_type()
                # 9: deflate64. This compression method fails for POD and for Morpheus.
                if zip_file.getinfo(member.filename).compress_type == 9:
                    log.error(f"Zip file contains a file with the unsupported DEFLATE64 compression type. This might be because the archive contains a very large file. Check for large files and re-zip the input.")
                    member_file_type.file_errors.append(ErrorCodesEnum.ERR_UNSUPPORTED_ZIP_COMPRESSION)
                    return [member_file_type]
                # don't store any component files in zip until confirmed that the zip has no TRX files
                if isinstance(member_file_type, FileFormatTrx):
                    # in case of an input zip with Courtsmart files, check that the zip contains an 8-digit folder on the same level as the .csx file
                    if Path(member.filename).match("*.csx"):
                        courtsmart_valid = False
                        for cs_file in zipfile.Path(self.path_to_temporary_file, Path(member.filename).parent.as_posix()+"/").iterdir():
                            if re.match(pattern="^\d{8}$", string=cs_file.name) and cs_file.is_dir():
                                courtsmart_valid = True
                        if not courtsmart_valid:
                            log.error(
                                f"No directory with an 8-digit name detected given the .csx file. Not a valid Courtsmart zip input file.")
                            member_file_type.file_errors.append(ErrorCodesEnum.ERR_INVALID_DIRECTORY_STRUCTURE)
                            return [member_file_type]
                    for extr_file in files_to_store:
                        try:
                            Path(extr_file.path_to_temporary_file).unlink(missing_ok=True)
                            log.info(f"-- Deleted {extr_file.path_to_temporary_file}")
                        except Exception as e:
                            log.error(exception_message_gen(
                                e, f"Failed to delete temporary file {extr_file.path_to_temporary_file}"))
                    files_to_store = []
                    trx_zip = FileFormatTrxZip(
                        self.file_name,
                        path_to_temporary_file=self.path_to_temporary_file)
                    trx_zip.path_to_temporary_file = os.path.abspath(trx_zip.path_to_temporary_file)
                    trx_zip.store_audio_file()
                    return [trx_zip]
                else:
                    zip_file.getinfo(member.filename).filename = re.sub(
                        '[^A-Za-z0-9\.\-_]+', '', zip_file.getinfo(member.filename).filename)
                    # sometimes the name of the top file in zip itself is just "/" as it's getting unpacked. Replace with dummy value.
                    if not member.filename:
                        member.filename = "default"
                    extracted_file_path = zip_file.extract(member, path)
                    if isinstance(self, FileFormatCaseTestifyZip):
                        if member.filename.endswith(".json"):
                            try:
                                remote_speaker_config = FileFormatCaseTestify.create_remote_speaker_config(
                                    extracted_file_path)
                            except Exception as e:
                                log.error(exception_message_gen(
                                    e, "Problem creating remote speaker config from the provided JSON"))
                                self.file_errors.append(ErrorCodesEnum.ERR_INVALID_JSON)
                                return [self]
                            finally:
                                Path(extracted_file_path).unlink(missing_ok=True)
                            continue
                        elif member.filename.endswith(".opus"):
                            extracted_file_type = FileFormatType(member.filename).get_file_type()
                        else:
                            log.warning(
                                f"Non-Opus and non-JSON file found in {self.file_name}. Ignoring file {member.filename}")
                            continue
                    else:
                        extracted_file_type = FileFormatType(member.filename).get_file_type(
                            is_paylod_type_with_and_without_diarization=self.is_paylod_type_with_and_without_diarization)
                    extracted_file_type.path_to_temporary_file = extracted_file_path
                    files_to_store.append(extracted_file_type)
        try:
            Path(self.path_to_temporary_file).unlink(missing_ok=True)
            log.info(f"-- Deleted {self.path_to_temporary_file}")
        except Exception as e:
            log.error(exception_message_gen(e, f"Failed to delete temporary file {self.path_to_temporary_file}"))
        uploaded_files = []
        for extracted_file in files_to_store:
            if isinstance(self, FileFormatCaseTestifyZip):
                extracted_file.file_info__remote_speaker_config = remote_speaker_config
            extracted_file.store_audio_file()
            if extracted_file.storage_successful:
                uploaded_files.append(extracted_file)
                try:
                    Path(extracted_file.path_to_temporary_file).unlink(missing_ok=True)
                    log.info(f"-- Deleted {extracted_file.path_to_temporary_file}")
                except Exception as e:
                    log.error(exception_message_gen(
                        e, f"Failed to delete temporary file {extracted_file.path_to_temporary_file}"))
        return uploaded_files


class FileFormatCaseTestifyZip(FileFormatZip):
    def get_file_with_record_attributes(self):
        self.file_info__accepted = True
        self.file_info__stored = True
        self.file_info__file_to_transcribe_uri = ""
        super().get_file_with_record_attributes()


class FileFormatCaseTestify(FileFormatAny):
    def get_file_with_record_attributes(self):
        self.file_info__file_to_transcribe_uri = ""
        super().get_file_with_record_attributes()

    @classmethod
    def create_remote_speaker_config(self, path_to_json_file):
        remote_speaker_config = ""
        with open(path_to_json_file, "r") as remote_speaker_config_file:
            remote_speaker_config = json.dumps(json.load(remote_speaker_config_file))
        return remote_speaker_config


class FileFormatTrx(FileFormatAny):
    def __init__(self,
                 file_name,
                 path_to_temporary_file=""):
        super().__init__(file_name, path_to_temporary_file)
        self.file_status_class = TRXFileStatusEnum
        self.file_record = TRXFileRecord()

    def get_file_system_and_base_paths(self):
        return get_file_system_and_base_paths(app_config.morpheus_azure_blob_connection_string,
                                              specified_input_container=app_config.morpheus_azure_container_name,
                                              specified_output_container=app_config.morpheus_azure_container_name)

    def store_audio_file(self) -> List:
        zip_file_name = os.path.splitext(os.path.basename(self.file_name))[0] + ".zip"
        # TRX files need to preserve their name exactly as the original submitted file. Failure to do so migh result in a Morpheus error.
        # File submission to POD creates a file with a guaranteed unique name in the system temp dir for all files.
        # For TRX files, we need to create a directory with a guaranteed unique name, move TRX file there, and rename back to the original name.
        temp_dir = tempfile.mkdtemp()
        try:
            path_to_temporary_file = os.path.join(temp_dir, self.file_name)
            os.replace(self.path_to_temporary_file, path_to_temporary_file)
            self.path_to_temporary_file = path_to_temporary_file
            with zipfile.ZipFile(zip_file_name, mode="w") as zip_file:
                zip_file.write(self.path_to_temporary_file)
        except Exception as e:
            log.error(exception_message_gen(e, f"Issue encountered when storing a single TRX file as a zip."))
        finally:
            [temp_file.unlink() for temp_file in Path(temp_dir).iterdir() if temp_file.is_file()]
            try:
                Path(temp_dir).rmdir()
            except Exception as e:
                log.error(exception_message_gen(e, f"Tried removing {temp_dir} but failed."))
        zip_file_with_type = FileFormatType(zip_file_name).get_file_type()
        zip_file_with_type.path_to_temporary_file = os.path.abspath(zip_file_name)
        return zip_file_with_type.store_audio_file()

    def get_file_with_record_attributes(self):
        super().get_file_with_record_attributes()
        self.file_info__accepted = True
        self.file_info__stored = True
        self.file_record.morpheus_job_id = 0

    def populate_file_attribute_info_from_record(self, file_record):
        raise AttributeError("'FileFormatTrx' object has no attribute 'get_file_with_attributes_from_record'")


class FileFormatTrxZip(FileFormatTrx):
    def store_audio_file(self) -> List:
        file_system, input_path, _ = super().get_file_system_and_base_paths()
        unique_string = str(uuid.uuid4())
        self.file_info__uri = os.path.join(input_path, f'{unique_string}_{self.file_name}')
        try:
            # upload TRX .zip to blob storage for TRX files
            file_system.upload(self.path_to_temporary_file, self.file_info__uri)
            self.storage_successful = True
            self.file_info__stored = True
        except Exception as e:
            self.storage_successful = False
            log.error(f"Upload to Azure blob storage failed. \
                      File: {self.path_to_temporary_file} \
                      Target location: {self.file_info__uri}")
        finally:
            self.get_file_with_record_attributes()
        return [self]


class FileFormatSgmca(FileFormatAny):
    def __init__(self,
                 file_name,
                 path_to_temporary_file="",
                 is_paylod_type_with_and_without_diarization=False):
        super().__init__(file_name, path_to_temporary_file)
        self.convert_to_format = "convert_sgmca2mp3"
        if is_paylod_type_with_and_without_diarization:
            self.convert_to_format = "convert_sgmca2wav"

    def get_file_with_record_attributes(self):
        super().get_file_with_record_attributes()
        self.file_info__accepted = True


class FileFormatOpen(FileFormatAny):
    def get_file_with_record_attributes(self):
        self.file_info__file_name = self.file_name
        ffprobe_info = {}

        # ffprobe should work if file is a proper media file.
        try:
            ffprobe_info = ffmpeg.probe(self.path_to_temporary_file)
        except Exception as e:
            log.error("An error occurred while using FFPROBE on the incoming file.")
            log.error(exception_message_gen(e))
            self.file_errors.append(ErrorCodesEnum.ERR_INVALID_AUDIO)

        if 'format' in ffprobe_info:
            try:
                self.file_info__size = ffprobe_info["format"]["size"]
                self.file_info__length = ffprobe_info["format"]["duration"]
                self.file_info__bit_rate = ffprobe_info["format"]["bit_rate"]
                self.file_info__accepted = False
                if ffprobe_info["format"]["probe_score"] > ffprobe_format_magic_number:
                    if 'streams' in ffprobe_info:
                        for i, x in enumerate(ffprobe_info["streams"]):
                            if ffprobe_info["streams"][i]["codec_type"] == "audio":
                                self.file_info__accepted = True
                                self.file_info__original_number_of_channels = ffprobe_info["streams"][i]["channels"]
                                self.file_info__sample_rate = ffprobe_info["streams"][i]["sample_rate"]
                                self.file_info__original_encoding = ffprobe_info["streams"][i]["codec_name"]
                                break
            except Exception as e:
                log.error(exception_message_gen(
                    e, f"Something went wrong populating file_info with info from streams for file_name = {self.file_name}"))
                self.file_errors.append(ErrorCodesEnum.ERR_INVALID_AUDIO)
        else:
            self.file_errors.append(ErrorCodesEnum.ERR_INVALID_AUDIO)
        # confirm that remote channel config is compatible with file info
        if self.file_info__remote_speaker_config:
            try:
                json_channel_numbers = [
                    speaker["channel_number"] for speaker in json.loads(self.file_info__remote_speaker_config)
                ]
                if not all([str(chan_num).isdigit() for chan_num in json_channel_numbers]):
                    log.error(f"Invalid remote speaker config. Channels listed in remote speaker config must all be numeric.")
                    self.file_info__accepted = False
                    self.file_errors.append(ErrorCodesEnum.ERR_INVALID_JSON)
                elif min(json_channel_numbers) != 0:
                    log.error(f"Invalid remote speaker config. Channels listed in remote speaker config must start with 0.")
                    self.file_info__accepted = False
                    self.file_errors.append(ErrorCodesEnum.ERR_INVALID_JSON)
                elif max(json_channel_numbers) >= int(self.file_info__original_number_of_channels):
                    # this error should be triggered even if the number of speaker entries in the JSON is the same as the number of audio channels, if there's a channel in the JSON with a number that exceeds audio channel count
                    log.error(
                        f"Invalid remote speaker config. Numbers for channels listed in remote speaker config cannot exceed the original number of channels in the audio file.")
                    self.file_info__accepted = False
                    self.file_errors.append(ErrorCodesEnum.ERR_MISMATCHED_INPUTS)
                elif max(json_channel_numbers) < int(self.file_info__original_number_of_channels)-1:
                    # this error should be triggered even if the number of speaker entries in the JSON is the same as the number of audio channels, like if there's a channel in the JSON with a repeat number (0, 1, 2, 2)
                    log.error(
                        f"Invalid remote speaker config. Numbers for channels listed in remote speaker config cannot end on a number smaller than n_channels-1.")
                    self.file_info__accepted = False
                    self.file_errors.append(ErrorCodesEnum.ERR_MISMATCHED_INPUTS)
                elif len(set(json_channel_numbers)) != int(self.file_info__original_number_of_channels):
                    # the check above works because the JSON passed previous checks. It must come after the other checks.
                    log.error(
                        f"Invalid remote speaker config. Numbers for channels in JSON shouldn't repeat (e.g. not [0, 2, 3, 2]) and should match the number of audio channels.")
                    self.file_info__accepted = False
                    self.file_errors.append(ErrorCodesEnum.ERR_MISMATCHED_INPUTS)
            except Exception as e:
                log.error(exception_message_gen(e, f"Something went wrong parsing remote speaker config"))
                self.file_info__accepted = False
                self.file_errors.append(ErrorCodesEnum.ERR_INVALID_JSON)
        self.file_record.input_file_original_name = self.file_info__file_name
        self.file_record.input_file_uri = self.file_info__uri
        self.file_record.input_file_to_transcribe_uri = self.file_info__file_to_transcribe_uri
        self.file_record.input_file_length = float(self.file_info__length)
        self.file_record.input_file_original_number_of_channels = int(self.file_info__original_number_of_channels)
        self.file_record.input_file_original_bit_rate = int(self.file_info__bit_rate)
        self.file_record.input_file_original_sample_rate = int(self.file_info__sample_rate)
        self.file_record.input_file_original_encoding = self.file_info__original_encoding
        self.file_record.input_file_size = int(self.file_info__size)
        self.file_record.output_file_uri_audio = self.file_info__output_audio_file_location
        self.file_record.output_file_uri_audio_converted = self.file_info__converted_output_audio_file_location
        self.file_record.remote_speaker_config = self.file_info__remote_speaker_config


class FileFormatOpus(FileFormatOpen):
    def __init__(self,
                 file_name,
                 path_to_temporary_file="",
                 is_paylod_type_with_and_without_diarization=False):
        super().__init__(
            file_name, path_to_temporary_file,
            is_paylod_type_with_and_without_diarization=is_paylod_type_with_and_without_diarization)
        self.convert_to_format = "convert_ogg_opus2mp3"
