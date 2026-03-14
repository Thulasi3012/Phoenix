import subprocess
from pathlib import Path
import sox
import ffmpeg
import numpy as np
import time
import tempfile
import os.path
from log.logger import getAppLogger
from models.db.records import TRXFileRecord
from services.request_service import MorpheusRequestService
from config.config import AppConfig
from azure.storage.blob import BlobSasPermissions
import azure.storage.blob as asb
from services.db_service import DbService, get_celery_db_session
from datetime import datetime, timezone, timedelta
from models.constants.file_status import TRXFileStatusEnum
import struct
import uuid
import random
import re
from services.common_utils import exception_message_gen

log = getAppLogger()
app_config = AppConfig.get_config()

session = get_celery_db_session()


class ConversionService:

    @classmethod
    # list_of_open_files_with_inputs = {open_format_file_with_type: [trx_files_with_type]}
    def convert_trx_m4a2sgmca(self, list_of_open_files_with_inputs):
        import operator
        output_files_with_sgmca_location = []
        sorted_files = sorted(list(list_of_open_files_with_inputs), key=operator.attrgetter(
            "file_info__location", "file_info__start_time"))

        sgmca_lists = {}
        for open_format_file in sorted_files:
            file_system, _, _ = open_format_file.get_file_system_and_base_paths()
            if file_system.exists(open_format_file.file_info__uri):
                file_system.download(open_format_file.file_info__uri, open_format_file.path_to_temporary_file)
                log.warning(
                    f"file_system.download({open_format_file.file_info__uri}, {open_format_file.path_to_temporary_file})")
            _, file_extension = os.path.splitext(open_format_file.path_to_temporary_file)
            open_format_file.path_to_converted_file = open_format_file.path_to_temporary_file.replace(
                file_extension, ".opus")
            try:
                cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-stats", "-guess_layout_max", "0", "-y", "-i",
                       open_format_file.path_to_temporary_file, "-map_metadata", "-1:g", "-mapping_family", "255", open_format_file.path_to_converted_file]
                log.info(f"Running FFMPEG with the following call arguments: {cmd}")
                subprocess.run(cmd, check=True)
                log.info(f"FFMPEG conversion successful")
            except Exception as e:
                log.error(f"Something went wrong with ffmpeg during m4a -> opus conversion")
                log.error(f"File {open_format_file.file_name} will NOT BE ADDED to the SGMCA file.")
                log.error(str(e))
                open_format_file.path_to_converted_file = ""
                continue
            sgmca_title = f"{open_format_file.file_info__location}_{open_format_file.file_info__start_time.year}-{open_format_file.file_info__start_time.month}-{open_format_file.file_info__start_time.day}.sgmca"
            sgmca_title = re.sub('[^A-Za-z0-9\.\-_]+', '', sgmca_title)
            open_format_file.file_record.output_file_uri_audio_converted = sgmca_title
            open_format_file.file_info__converted_output_audio_file_location = sgmca_title
            output_files_with_sgmca_location.append(open_format_file)
            if sgmca_lists.get(sgmca_title):
                prev_file = sgmca_lists[sgmca_title][-1]
                time_offset += (open_format_file.file_info__start_time - prev_file.file_info__start_time).seconds
                file_order += 1
                open_format_file.time_offset = time_offset
                open_format_file.file_order = file_order
                sgmca_lists[sgmca_title].append(open_format_file)
            else:
                sgmca_lists[sgmca_title] = [open_format_file]
                time_offset = 0                     # this works because files are sorted by location and date, so sgmca_titles are sorted, too
                file_order = 0
            DbService.update_transcription_time_offset(
                session, open_format_file.file_record.file_id, float(time_offset))
            DbService.update_file_concat_order(session, open_format_file.file_record.file_id, int(file_order))

        for sgmca_file_title, list_of_open_files_with_type in sgmca_lists.items():
            # https://dev.azure.com/Stenograph/MAXScribe/_wiki/wikis/MAXScribe.wiki/227/SGMCA-File-Structure
            # sgmca file header (little endian):
            # hex: [28 00 00 00] [01 00 00 00] [D9 9F 34 BC CF 20 4C 45 9F 33 48 2D 0E FE 37 E6] [00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00                    ]
            #      [header size] [version num] [audio guid                                     ] [transcript guid                                                    ]
            #      [int32      ] [int32      ] [int16 x8                                       ] [int16 x8                                                           ]
            #      [[40,0,0,0] ] [[1,0,0,0]  ] [b'\xd9\x9f4\xbc\xcf LE\x9f3H-\x0e\xfe7\xe6'    ] [b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00']
            ####################
            # sgmca chunk header (little endian):
            # hex: [38 00 00 00] [01 00 00 00] [02 00 00 00] [00 00 00 00] [32 30 32 33 2D 30 38 2D 30 34 54 30 38 3A 31 36 3A 34 33 2D 30 36 30 30 00 00 00 00 00 00 00 00] [0A 0F 1A 00 00 00 00 00 ]
            #      [header size] [version num] [audio type ] [some flags ] [BOC timestamp                                            the end seems to have 8 "zero" bytes  ] [chunk size              ]
            #      [int32 x1   ] [int32 x1   ] [int32?     ] [int32 x1   ] [char x32                                                                                       ] [int64 x1                ]
            #      [[56,0,0,0] ] [[1,0,0,0]  ] [[2,0,0,0]  ] [[0,0,0,0]  ] [b'2023-08-04T08:16:43-0600\x00\x00\x00\x00\x00\x00\x00\x00'                                    ] [1,707,786 bytes in chunk ]

            with open(sgmca_file_title, "wb") as sgmcafile:
                file_header_size = struct.pack("<L", 40)
                file_header_version = struct.pack("<L", 1)
                rdm = random.Random()
                file_header_audio_guid = uuid.UUID(int=rdm.getrandbits(128), version=4)
                file_header_audio_guid = file_header_audio_guid.bytes
                file_header_transcript_guid = struct.pack("<8H", 0, 0, 0, 0, 0, 0, 0, 0)  # transcript GUID is zero
                file_header = file_header_size + \
                    file_header_version + \
                    file_header_audio_guid + \
                    file_header_transcript_guid
                sgmcafile.write(file_header)
                log.info(f"SGMCA: writing file header to file={sgmca_file_title}")

                chunk_header_size = struct.pack("<L", 56)
                chunk_header_version = struct.pack("<L", 1)
                chunk_header_audiotype = struct.pack("<L", 2)
                chunk_header_flags = struct.pack("<L", 0)

                for open_format_file_with_attributes in list_of_open_files_with_type:
                    chunk_header_timestamp = open_format_file_with_attributes.file_info__start_time.strftime(
                        "%Y-%m-%dT%H:%M:%S%z")
                    ts_extrabytes = bytes(32-len(chunk_header_timestamp))
                    ts_bytearray = bytearray(chunk_header_timestamp, encoding="utf-8")
                    ts_bytearray.extend(ts_extrabytes)
                    chunk_header_chunk_size = struct.pack("<Q", int(os.path.getsize(
                        open_format_file_with_attributes.path_to_converted_file)))
                    chunk_header = chunk_header_size + \
                        chunk_header_version + \
                        chunk_header_audiotype + \
                        chunk_header_flags + \
                        ts_bytearray + \
                        chunk_header_chunk_size
                    sgmcafile.write(chunk_header)
                    log.info(f"SGMCA: writing chunk header to file={sgmca_file_title}")

                    # TODO: right now the OpusTags in the second packet don't have the info that MaxScribe usually encodes, like TITLE (SGMCA title), ARTIST ("Stenograph") etc
                    #       It's probably not a big deal but would be good to add it.
                    with open(open_format_file_with_attributes.path_to_converted_file, "rb") as opusfile:
                        opusbytes = opusfile.read()
                        sgmcafile.write(opusbytes)
                        log.info(f"SGMCA: writing opus segment to file={sgmca_file_title}")
                    try:
                        Path(open_format_file_with_attributes.path_to_temporary_file).unlink(missing_ok=True)
                        log.info(f"-- Deleted {open_format_file_with_attributes.path_to_temporary_file}")
                    except Exception as e:
                        log.error(exception_message_gen(
                            e, f"Failed to delete temporary file {open_format_file_with_attributes.path_to_temporary_file}"))
                    try:
                        Path(open_format_file_with_attributes.path_to_converted_file).unlink(missing_ok=True)
                        log.info(f"-- Deleted {open_format_file_with_attributes.path_to_converted_file}")
                    except Exception as e:
                        log.error(exception_message_gen(
                            e, f"Failed to delete temporary file {open_format_file_with_attributes.path_to_converted_file}"))

        return output_files_with_sgmca_location

    @classmethod
    def convert_trx2openformat(self, trx_file_record=TRXFileRecord):
        MORPHEUS_TOKEN = app_config.morpheus_token
        SAS_TOKEN_LIFETIME_IN_DAYS = app_config.sas_token_lifetime_in_days
        ACCOUNT_NAME = app_config.morpheus_azure_account_name
        CONTAINER_NAME = app_config.morpheus_azure_container_name
        ACCOUNT_KEY = app_config.morpheus_azure_account_key
        PERMISSIONS = BlobSasPermissions(read=True)
        EXPIRY = datetime.now(timezone.utc) + timedelta(days=int(SAS_TOKEN_LIFETIME_IN_DAYS))

        trx_zip_uri = trx_file_record.input_file_uri
        trx_zip_id = trx_file_record.file_id
        trx_zip_blob_name = str(trx_zip_uri).replace(f"{CONTAINER_NAME}/", "", 1)

        try:
            sas = asb.generate_blob_sas(account_name=ACCOUNT_NAME,
                                        container_name=CONTAINER_NAME,
                                        blob_name=trx_zip_blob_name,
                                        account_key=ACCOUNT_KEY,
                                        permission=PERMISSIONS,
                                        expiry=EXPIRY)
        except Exception as e:
            log.error(exception_message_gen(e, f"Error generating SAS"))
            if DbService.update_file_status(session, trx_zip_id, TRXFileStatusEnum.SAS_Token_Create_Failure.value, TRXFileRecord):
                log.info(f'File status for file {trx_zip_id} updated as SAS_Token_Create_Failure in the database')
            else:
                log.error(f"Failed to update TRX file record in the database")
            return

        if sas:
            trx_zip_uri_with_sas = f'https://{ACCOUNT_NAME}.blob.core.windows.net/{trx_zip_uri}?{sas}'
        else:
            log.error(
                f"An error occurred in obtaining the Azure SAS token for the following azure blob name: {trx_zip_uri}")

        submitted_job_id = MorpheusRequestService.submit_trx_zip_to_morpheus(
            MORPHEUS_TOKEN, trx_zip_uri_with_sas, trx_zip_id, trx_file_record.task_id)

        if not submitted_job_id:
            log.error(f"Error getting a Morpheus job id (file={trx_zip_uri}, id={trx_zip_id})")
            return None

        DbService.update_morpheus_job_id(session, trx_file_record.task_id, int(submitted_job_id))

        job_status = MorpheusRequestService.check_morpheus_job_status(MORPHEUS_TOKEN, submitted_job_id, trx_zip_id)
        if job_status == "timeout":
            log.error(f"Error completing Morpheus job (Morpheus job id={submitted_job_id})")
            log.error(
                f"The Morpheus job timed out. Usually this means a failed job. Consider checking its status manually if debugging.")
            return None

        log.info(f"Morpheus job {submitted_job_id} completed without a timeout")
        output_files_with_inputs = MorpheusRequestService.get_morpheus_job_results(
            MORPHEUS_TOKEN, submitted_job_id, trx_zip_id, trx_file_record.task_id)
        if not output_files_with_inputs:
            log.error(f"Morpheus job failed to generate any output files (Morpheus job id={submitted_job_id})")
            return None

        output_files_downloaded_with_inputs = MorpheusRequestService.download_output_files(
            output_files_with_inputs, submitted_job_id, trx_zip_id)
        if not output_files_downloaded_with_inputs:
            log.error(f"Failed to download any output files from Morpheus (Morpheus job id={submitted_job_id})")
            return None

        return output_files_downloaded_with_inputs

    @classmethod
    def convert_sgmca2ogg(self, sgmca_file_with_type):
        from models.constants.file_format_types import FileFormatType

        IS_EOF = False

        # See https://dev.azure.com/Stenograph/MAXScribe/_wiki/wikis/MAXScribe.wiki/227/SGMCA-File-Structure
        # Correction to the wiki: headers are stored in little endian format

        dtype_fileheader = np.dtype([('file_header_size', '<u4', 1), ('version_number_file',
                                    '<u4', 1), ('audio_guid', '<u2', 8), ('transcript_guid', '<u2', 8)])
        dtype_chunkheader = np.dtype([('chunk_header_size', '<u4', 1), ('version_number_chunk', '<u4', 1),
                                     ('audio_type', '<u4', 1), ('flags', '<u4', 1), ('timestamp', 'B', 32), ('chunk_size', '<u8', 1)])
        dtype_audiodata = np.dtype([('audio_data', 'B')])

        tfm = sox.Transformer()
        sgmca_file_path = sgmca_file_with_type.path_to_temporary_file

        with open(sgmca_file_path, mode='rb') as sgmca_file_obj:

            curr_byte_pos = 0
            timestamp_curr_chunk = 0
            timestamp_prev_chunk = 0
            duration_previous_chunk_seconds = 0
            duration_previous_chunk_audio_seconds = 0

            chunk_count = 0

            numpy_array_fileheader = np.fromfile(sgmca_file_obj, dtype=dtype_fileheader, count=1)
            file_header_length = numpy_array_fileheader[0][0]

            curr_byte_pos = int(curr_byte_pos) + int(file_header_length)
            sgmca_file_obj.seek(int(curr_byte_pos))

            ffmpeg_concat_line = ""
            cleanup_files = []

            while not IS_EOF:
                try:
                    chunk_count += 1
                    numpy_array_chunkheader = np.fromfile(sgmca_file_obj, dtype=dtype_chunkheader, count=1)
                    chunk_header_length = numpy_array_chunkheader[0][0]

                    curr_byte_pos = int(curr_byte_pos) + int(chunk_header_length)
                    sgmca_file_obj.seek(int(curr_byte_pos))

                    audio_chunk_length = numpy_array_chunkheader[0][-1]

                    timestamp = numpy_array_chunkheader[0][-2]
                    timestamp_list = ([chr(int(c)) for c in timestamp])
                    timestamp = ''.join(timestamp_list[:-8])

                    timestamp_curr_chunk = time.mktime(time.strptime(timestamp, '%Y-%m-%dT%H:%M:%S%z'))

                    numpy_array_audiodata = np.fromfile(sgmca_file_obj, dtype=dtype_audiodata, count=audio_chunk_length)

                    ogg_file_info = None
                    ogg_file_basename = ""
                    fixed_file_name = ""

                    # we need to convert .sgmca to .ogg, not .opus, because sox can't process .opus files.
                    # we need to use sox because it's the most reasonable way to create silence-only multichannel audiofiles.
                    with tempfile.NamedTemporaryFile(suffix='.ogg', delete=False, dir=".") as ogg_tmp_file:
                        with open(ogg_tmp_file.name, 'wb') as ogg_file_writer:
                            ogg_file_writer.write(numpy_array_audiodata.tobytes())
                            ogg_file_name = ogg_tmp_file.name

                        ogg_file_basename = os.path.basename(ogg_file_name)
                        fixed_file_name = f"fixedheader_{ogg_file_basename}"
                        try:
                            # don't use "-c copy" because file needs to be re-encoded
                            cmd = [
                                "ffmpeg", "-hide_banner", "-loglevel", "error", "-stats", "-guess_layout_max", "0",
                                "-y", "-ss", "0", "-i", ogg_file_name, "-mapping_family", "255", fixed_file_name
                            ]
                            subprocess.run(cmd, check=True)
                        except Exception as e:
                            log.error(exception_message_gen(
                                e, f"Something went wrong with ffmpeg during sgmca->ogg->fixed_ogg conversion"))
                            return None
                        finally:
                            try:
                                Path(ogg_file_name).unlink(missing_ok=True)
                                log.info(f"-- Deleted {ogg_file_name}")
                            except Exception as e:
                                log.error(exception_message_gen(e, f"Failed to delete temporary file {ogg_file_name}"))

                        ogg_file_info = ffmpeg.probe(f"{fixed_file_name}")
                        ogg_file_num_channels = ogg_file_info["streams"][0]["channels"]
                        tfm.channels(n_channels=ogg_file_num_channels)

                        if chunk_count > 1:
                            duration_previous_chunk_seconds = timestamp_curr_chunk - timestamp_prev_chunk
                            duration_previous_chunk_silence_seconds = duration_previous_chunk_seconds - duration_previous_chunk_audio_seconds
                            if duration_previous_chunk_silence_seconds > 0:
                                silence_filename = f"silence-segment_mono_{ogg_file_basename}"
                                multichannel_silence_filename = f"{ogg_file_num_channels}ch_{silence_filename}"
                                try:
                                    cmd = [
                                        "ffmpeg", "-hide_banner", "-loglevel", "error", "-stats", "-y", "-f", "lavfi",
                                        "-i", "anullsrc=channel_layout=mono:sample_rate=48000", "-t",
                                        str(duration_previous_chunk_silence_seconds), silence_filename
                                    ]
                                    subprocess.run(cmd, check=True)
                                except Exception as e:
                                    log.error(exception_message_gen(
                                        e, f"Something went wrong with ffmpeg during silence file generation"))
                                    Path(fixed_file_name).unlink(missing_ok=True)
                                    log.info(f"-- Deleted {fixed_file_name}")
                                    Path(silence_filename).unlink(missing_ok=True)
                                    log.info(f"-- Deleted {silence_filename}")
                                    for file in cleanup_files:
                                        Path(file).unlink(missing_ok=True)
                                        log.info(f"-- Deleted {file}")
                                    return None

                                # Using sox to change number of channels because it's a huge pain in FFMPEG
                                tfm.build(silence_filename, multichannel_silence_filename)
                                ffmpeg_concat_line = ffmpeg_concat_line + f"file {multichannel_silence_filename}" + "\n"
                                cleanup_files.append(silence_filename)
                                cleanup_files.append(multichannel_silence_filename)

                        ffmpeg_concat_line = ffmpeg_concat_line + f"file {fixed_file_name}" + "\n"
                        cleanup_files.append(fixed_file_name)

                    timestamp_prev_chunk = timestamp_curr_chunk
                    duration_previous_chunk_audio_seconds = float(ogg_file_info["format"]["duration"])
                    sgmca_file_with_type.file_info__length += duration_previous_chunk_audio_seconds

                    curr_byte_pos = int(curr_byte_pos) + int(audio_chunk_length)
                    sgmca_file_obj.seek(int(curr_byte_pos))

                    if not sgmca_file_obj.read(1):
                        IS_EOF = True
                    else:
                        sgmca_file_obj.seek(int(curr_byte_pos))
                except Exception as e:
                    log.error(exception_message_gen(
                        e, f"Something went wrong processing SGMCA file for conversion to Ogg (SGMCA file: {sgmca_file_path})"))

        sgmca_file_basename = os.path.basename(sgmca_file_path).split('.')[0]
        final_ogg_file_path = f"{sgmca_file_basename}.ogg"
        ogg_file_with_type = FileFormatType(final_ogg_file_path).get_file_type()
        ogg_file_with_type.path_to_temporary_file = os.path.abspath(final_ogg_file_path)
        ogg_file_with_type.file_info__length = sgmca_file_with_type.file_info__length

        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False, dir=".") as concatfile_tmp_file:
            with open(concatfile_tmp_file.name, "w") as concatfile_writer:
                concatfile_writer.write(ffmpeg_concat_line)
        try:
            cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-stats", "-f", "concat", "-safe", "0",
                   "-y", "-i", concatfile_tmp_file.name, "-c", "copy", ogg_file_with_type.path_to_temporary_file]
            subprocess.run(cmd, check=True)
        except Exception as e:
            log.error(exception_message_gen(e, f"Something went wrong with ffmpeg during audio file concatenation"))
            return None
        finally:
            try:
                Path(concatfile_tmp_file.name).unlink(missing_ok=True)
                log.info(f"-- Deleted {concatfile_tmp_file.name}")
            except Exception as e:
                log.error(exception_message_gen(e, f"Failed to delete temporary file {concatfile_tmp_file.name}"))
            try:
                for file in cleanup_files:
                    Path(file).unlink(missing_ok=True)
                    log.info(f"-- Deleted {file}")
            except Exception as e:
                log.error(exception_message_gen(e, f"Failed to delete temporary file {file}"))

        return ogg_file_with_type

    @classmethod
    def convert_ogg_opus2mp3(self, ogg_opus_file_with_type):
        from models.constants.file_format_types import FileFormatType
        ogg_opus_file_path = ogg_opus_file_with_type.path_to_temporary_file
        ogg_opus_file_basename = os.path.basename(ogg_opus_file_path).split('.')[0]
        mp3_file_path = f"{ogg_opus_file_basename}.mp3"
        mp3_file_with_type = FileFormatType(mp3_file_path).get_file_type()
        mp3_file_with_type.path_to_temporary_file = os.path.abspath(mp3_file_path)
        mp3_file_path = mp3_file_with_type.path_to_temporary_file
        ogg_opus_file_info = ffmpeg.probe(f"{ogg_opus_file_path}")
        ogg_opus_file_num_channels = int(ogg_opus_file_info["streams"][0]["channels"])
        try:
            log.info(f"Trying to convert {ogg_opus_file_path} to {mp3_file_path} with FFMPEG")
            if ogg_opus_file_num_channels == 1:
                cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-stats", "-y", "-i", ogg_opus_file_path, "-vn", "-ar",
                       "16000", "-ac", "1", "-b:a", "192k", mp3_file_path]   # use 1c (mono) for mp3 when original is 1 channel
                subprocess.run(cmd, check=True)
            else:
                pan_filter_string = ConversionService.create_pan_filter_string(
                    1, ogg_opus_file_num_channels)       # we want a mono mp3
                if pan_filter_string:
                    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-stats", "-i", ogg_opus_file_path,
                           "-filter_complex", f"{pan_filter_string}", "-vn", "-ar", "16000", "-b:a", "192k", mp3_file_path]
                    subprocess.run(cmd, check=True)
                else:
                    log.error(
                        "Error creating a filter string for ffmpeg conversion to mp3. The rest of the conversion will fail. Exiting now.")
                    return None
            log.info("Conversion successful.")
            return mp3_file_with_type
        except Exception as e:
            log.error(exception_message_gen(e, f"Something went wrong with ffmpeg during the opus/ogg -> mp3 conversion"))
            log.error(f"Cleaning up files: {mp3_file_path}, {ogg_opus_file_path}")
            try:
                Path(mp3_file_path).unlink(missing_ok=True)
                log.info(f"-- Deleted {mp3_file_path}")
            except Exception as e:
                log.error(exception_message_gen(e, f"Failed to delete temporary file {mp3_file_path}"))
            try:
                Path(ogg_opus_file_path).unlink(missing_ok=True)
                log.info(f"-- Deleted {ogg_opus_file_path}")
            except Exception as e:
                log.error(exception_message_gen(e, f"Failed to delete temporary file {ogg_opus_file_path}"))
            return None

    @classmethod
    def convert_sgmca2mp3(self, sgmca_file_with_type):
        try:
            ogg_file_with_type = ConversionService.convert_sgmca2ogg(sgmca_file_with_type)
        except Exception as e:
            log.error(
                e, f"Something went wrong converting SGMCA to Ogg. SGMCA file: {sgmca_file_with_type.path_to_temporary_file}; Ogg file: {ogg_file_with_type.path_to_temporary_file}")
            log.error(
                f"Cleaning up files: {sgmca_file_with_type.path_to_temporary_file}, {ogg_file_with_type.path_to_temporary_file}")
            try:
                Path(sgmca_file_with_type.path_to_temporary_file).unlink(missing_ok=True)
                log.info(f"-- Deleted {sgmca_file_with_type.path_to_temporary_file}")
            except Exception as e:
                log.error(exception_message_gen(
                    e, f"Failed to delete temporary file {sgmca_file_with_type.path_to_temporary_file}"))
            try:
                Path(ogg_file_with_type.path_to_temporary_file).unlink(missing_ok=True)
                log.info(f"-- Deleted {ogg_file_with_type.path_to_temporary_file}")
            except Exception as e:
                log.error(exception_message_gen(
                    e, f"Failed to delete temporary file {ogg_file_with_type.path_to_temporary_file}"))
            return None
        try:
            mp3_file_with_type = ConversionService.convert_ogg_opus2mp3(ogg_file_with_type)
        except Exception as e:
            log.error(
                e, f"Something went wrong converting Ogg to MP3. Ogg file: {ogg_file_with_type.path_to_temporary_file}; MP3 file: {mp3_file_with_type.path_to_temporary_file}")
            log.error(
                f"Cleaning up files: {ogg_file_with_type.path_to_temporary_file}, {mp3_file_with_type.path_to_temporary_file}")
            try:
                Path(ogg_file_with_type.path_to_temporary_file).unlink(missing_ok=True)
                log.info(f"-- Deleted {ogg_file_with_type.path_to_temporary_file}")
            except Exception as e:
                log.error(exception_message_gen(
                    e, f"Failed to delete temporary file {ogg_file_with_type.path_to_temporary_file}"))
            try:
                Path(mp3_file_with_type.path_to_temporary_file).unlink(missing_ok=True)
                log.info(f"-- Deleted {mp3_file_with_type.path_to_temporary_file}")
            except Exception as e:
                log.error(exception_message_gen(
                    e, f"Failed to delete temporary file {mp3_file_with_type.path_to_temporary_file}"))
            return None
        return [ogg_file_with_type, mp3_file_with_type]

    @classmethod
    def create_pan_filter_string(self, target_channels, incoming_channels):
        # ffmpeg needs a way to figure out how to downmix channels (e.g. stereo to mono; 16 ch to stereo) when the original audio channel layout is not a pre-defined standard
        # we need to create a filter string to distribute an arbitrary number of channels among an arbitrary number of channels
        # "pan=1c|c0=c1+c2+c3+c4+c5+c6+c7+c8+c9+c10+c11" (12 channels to mono)
        # "pan=2c|c0=c2+c3+c4|c1=c5+c6+c7" (8 channels to stereo)

        if incoming_channels < target_channels:
            log.warning(
                f"Number of channels in source file is smaller than number of channels in target file ({incoming_channels} < {target_channels})")
            log.warning(f"TODO: Filter string will create additional channels")
            # TODO
            # "pan=2c|c0=c0|c1=c0"
            return None
        if incoming_channels == 0 or target_channels == 0:
            log.error(
                f"Number of channels in source file or target file cannot be zero. incoming_channels={incoming_channels}, target_channels={target_channels}")
            return None

        channel_list = list(map(lambda ch: "c"+str(ch), range(0, incoming_channels)))
        pan_filter_string = f"pan={target_channels}c"
        start = target_channels
        group_size, extra = divmod(len(channel_list), target_channels)

        if incoming_channels == target_channels:
            pan_filter_string += "|"+"|".join(list(map(lambda chch: chch+"="+chch, channel_list)))
        else:
            for nn in range(target_channels):
                channel_string = f"|{channel_list[nn]}={channel_list[nn]}"
                stop = start + group_size
                if nn == target_channels-1:
                    stop += extra
                if len(channel_list[start:stop]) > 0:
                    channel_string += "+"
                channel_string += "+".join(channel_list[start:stop])
                pan_filter_string += channel_string
                start = stop

        return pan_filter_string

    @classmethod
    def convert_sgmca2wav(self, sgmca_file_with_type):
        from models.constants.file_format_types import FileFormatType

        IS_EOF = False
        # See https://dev.azure.com/Stenograph/MAXScribe/_wiki/wikis/MAXScribe.wiki/227/SGMCA-File-Structure
        # Correction to the wiki: headers are stored in little endian format
        dtype_fileheader = np.dtype([('file_header_size', '<u4', 1), ('version_number_file',
                                    '<u4', 1), ('audio_guid', '<u2', 8), ('transcript_guid', '<u2', 8)])
        dtype_chunkheader = np.dtype(
            [
                ('chunk_header_size', '<u4', 1), ('version_number_chunk', '<u4', 1), ('audio_type', '<u4', 1),
                ('flags', '<u4', 1), ('timestamp', 'B', 32), ('chunk_size', '<u8', 1)
            ]
        )
        dtype_audiodata = np.dtype([('audio_data', 'B')])
        sgmca_file_path = sgmca_file_with_type.path_to_temporary_file
        sgmca_chunks = []

        with open(sgmca_file_path, mode='rb') as sgmca_file_obj:
            curr_byte_pos = 0
            audio_start_time = 0
            timestamp_curr_chunk = 0
            duration_previous_chunk_audio_seconds = 0
            chunk_count = 0

            numpy_array_fileheader = np.fromfile(sgmca_file_obj, dtype=dtype_fileheader, count=1)
            file_header_length = numpy_array_fileheader[0][0]

            curr_byte_pos = int(curr_byte_pos) + int(file_header_length)
            sgmca_file_obj.seek(int(curr_byte_pos))

            ffmpeg_concat_line = ""
            cleanup_files = []

            while not IS_EOF:
                try:
                    chunk_count += 1
                    numpy_array_chunkheader = np.fromfile(sgmca_file_obj, dtype=dtype_chunkheader, count=1)
                    chunk_header_length = numpy_array_chunkheader[0][0]

                    curr_byte_pos = int(curr_byte_pos) + int(chunk_header_length)
                    sgmca_file_obj.seek(int(curr_byte_pos))

                    audio_chunk_length = numpy_array_chunkheader[0][-1]

                    timestamp = numpy_array_chunkheader[0][-2]
                    timestamp_list = ([chr(int(c)) for c in timestamp])
                    timestamp = ''.join(timestamp_list[:-8])

                    timestamp_curr_chunk = time.mktime(time.strptime(timestamp, '%Y-%m-%dT%H:%M:%S%z'))
                    if chunk_count == 1:
                        audio_start_time = datetime.fromtimestamp(timestamp_curr_chunk)
                    chunk_start_time = datetime.fromtimestamp(timestamp_curr_chunk)

                    numpy_array_audiodata = np.fromfile(sgmca_file_obj, dtype=dtype_audiodata, count=audio_chunk_length)

                    ogg_file_info = None
                    fixed_file_name = ""

                    # we need to convert .sgmca to .ogg and then use ffmpeg to convert to m4a
                    with tempfile.NamedTemporaryFile(suffix='.ogg', delete=False, dir=".") as ogg_tmp_file:
                        with open(ogg_tmp_file.name, 'wb') as ogg_file_writer:
                            ogg_file_writer.write(numpy_array_audiodata.tobytes())
                            ogg_file_name = ogg_tmp_file.name

                        fixed_file_name = f"fixedheader_{Path(ogg_file_name).name}"
                        try:
                            # don't use "-c copy" because file needs to be re-encoded
                            cmd = [
                                "ffmpeg", "-hide_banner", "-loglevel", "error", "-stats", "-guess_layout_max", "0",
                                "-y", "-ss", "0", "-i", ogg_file_name, "-mapping_family", "255", fixed_file_name
                            ]
                            subprocess.run(cmd, check=True)
                        except Exception as e:
                            log.error(exception_message_gen(
                                e, "Something went wrong with ffmpeg during sgmca->ogg->fixed_ogg conversion"))
                            return None
                        finally:
                            try:
                                Path(ogg_file_name).unlink(missing_ok=True)
                                log.info(f"-- Deleted {ogg_file_name}")
                            except Exception as e:
                                log.error(exception_message_gen(e, f"Failed to delete temporary file {ogg_file_name}"))

                        ogg_file_info = ffmpeg.probe(f"{fixed_file_name}")
                        ogg_file_num_channels = ogg_file_info["streams"][0]["channels"]

                        ffmpeg_concat_line = ffmpeg_concat_line + f"file {fixed_file_name}" + "\n"
                        cleanup_files.append(fixed_file_name)

                    duration_previous_chunk_audio_seconds = float(ogg_file_info["format"]["duration"])
                    # Keep track of time segments
                    duration = timedelta(seconds=duration_previous_chunk_audio_seconds)
                    start_time = chunk_start_time - audio_start_time if chunk_count > 1 else timedelta(seconds=0)
                    sgmca_chunks.append(
                        {"start_time": str(start_time),
                         "end_time": str(start_time + duration)}
                    )

                    sgmca_file_with_type.file_info__length += duration_previous_chunk_audio_seconds

                    curr_byte_pos = int(curr_byte_pos) + int(audio_chunk_length)
                    sgmca_file_obj.seek(int(curr_byte_pos))

                    if not sgmca_file_obj.read(1):
                        IS_EOF = True
                    else:
                        sgmca_file_obj.seek(int(curr_byte_pos))
                except Exception as e:
                    log.error(exception_message_gen(
                        e, f"Something went wrong processing SGMCA file for conversion to Ogg (SGMCA file: {sgmca_file_path})"))

        final_wav_file_path = Path(sgmca_file_path).with_suffix(".wav").name
        wav_file_with_type = FileFormatType(final_wav_file_path).get_file_type()
        wav_file_with_type.path_to_temporary_file = os.path.abspath(final_wav_file_path)
        wav_file_with_type.file_info__length = sgmca_file_with_type.file_info__length

        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False, dir=".") as concatfile_tmp_file:
            with open(concatfile_tmp_file.name, "w") as concatfile_writer:
                concatfile_writer.write(ffmpeg_concat_line)
        try:
            log.info(f"Trying to convert {sgmca_file_path} to {wav_file_with_type.path_to_temporary_file} with FFMPEG")
            cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-stats", "-f", "concat", "-safe", "0",
                   "-y", "-i", concatfile_tmp_file.name, "-vn", "-c:a", "pcm_s24le", "-rf64", "always", "-ar", "16000",
                   "-ac", f"{ogg_file_num_channels}",
                   wav_file_with_type.path_to_temporary_file]
            subprocess.run(cmd, check=True)
            log.info("Conversion successful.")

        except Exception as e:
            log.error(exception_message_gen(e, "Something went wrong with ffmpeg during audio m4a file conversion"))
            return None
        finally:
            try:
                Path(concatfile_tmp_file.name).unlink(missing_ok=True)
                log.info(f"-- Deleted {concatfile_tmp_file.name}")
            except Exception as e:
                log.error(exception_message_gen(e, f"Failed to delete temporary file {concatfile_tmp_file.name}"))
            try:
                for file in cleanup_files:
                    Path(file).unlink(missing_ok=True)
                    log.info(f"-- Deleted {file}")
            except Exception as e:
                log.error(exception_message_gen(e, f"Failed to delete temporary file {file}"))

        return [wav_file_with_type, sgmca_chunks]
