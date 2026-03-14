# curl -X POST "https://stenograph-api.trxsandbox.devtrxchange.com/v2.2.3/jobs/process" \
#  -H "accept: application/json"\
#  -H "content-type: application/json"\
#  -H "x-api-key: 7Vqip1ExVN4KSo1BWtpyl73F2tisLeoF5HngCtTC" \
#  -d '{"inputUris":["https://phnxmorpheus.blob.core.windows.net/morpheus/Sample%205.zip?sv=2021-10-04&st=2023-11-27T17%3A04%3A24Z&se=2023-11-28T17%3A04%3A24Z&sr=b&sp=r&sig=LRYCg7CZHlKHQx12x2jYoiwnNFEa9nAWM3IfklD%2BvOg%3D"],"concat":true}' \

# curl -X GET "https://stenograph-api.trxsandbox.devtrxchange.com/v2.2.3/jobs/10" \
#  -H "accept: application/json"\
#  -H "x-api-key: 7Vqip1ExVN4KSo1BWtpyl73F2tisLeoF5HngCtTC" \

import requests
import os
import re
import time
import tempfile
from  datetime import datetime,timezone
from urllib.parse import urlparse
from config.config import AppConfig
from log.logger import getAppLogger
from models.constants.file_status import TRXFileStatusEnum
from models.constants.error_codes import ErrorCodesEnum
from models.db.records import TRXFileRecord
from services.db_service import DbService, get_celery_db_session
from dateutil import parser
from services.error_service import TRXErrorService
from services.common_utils import exception_message_gen
from urllib.parse import urlparse
from models.constants.payload_types import PayloadTypesEnum

app_config = AppConfig.get_config()
log = getAppLogger()
session = get_celery_db_session()

downloaded_output_files = {}

class MorpheusRequestService:

    @classmethod
    def submit_trx_zip_to_morpheus(self, token, uploaded_zip_uri, uploaded_zip_id, task_id):
        headers= { 'Accept' : 'application/json',
                    'Content-Type' : 'application/json',
                    'X-Api-Key' : f'{token}'
                }
        api_location = "/jobs/process"
        plan_type = "perminute"
        requested_payload = DbService.get_requested_payload_for_task_id(session, task_id)

        if requested_payload in [PayloadTypesEnum.Payload_TRX_SgmcaAudioNoPlaintextEncryptedJson.value]:
            plan_type = "subscription"
        log.info(f"Billing method for TRX: {plan_type} (requested_payload = {requested_payload})")
        request_to_submit = { "inputUris" : [f"{uploaded_zip_uri}"], "concat" : True,   "tags": {"planType": plan_type, "comment": ""} }
        uploaded_zip_uri_redacted = urlparse(uploaded_zip_uri)
        request_to_submit_logged = { "inputUris" : [f"...{uploaded_zip_uri_redacted.path}..."], "concat" : True,   "tags": {"planType": plan_type, "comment": ""} }
        log.info("Submitting TRX file(s) to Morpheus")
        log.info(f"JSON request: {request_to_submit_logged}")
        try:
            response = requests.post(app_config.morpheus_endpoint_url + api_location , headers=headers, json = request_to_submit)
            if DbService.update_file_status(session, uploaded_zip_id, TRXFileStatusEnum.File_Submitted.value, TRXFileRecord):
                log.info(f'File status for file {uploaded_zip_id} updated as File_Submitted in the database')
            else:
                log.error(f"Failed to update TRX file record in the database")
            if not response.status_code == 200:
                log.error("Unsuccessful status code returned from Morpheus request")
                log.error(f"Response code: {response.status_code}")
                log.error(f"Response text: {response.text}")
                if DbService.update_file_status(session, uploaded_zip_id, TRXFileStatusEnum.File_Submission_Failure.value, TRXFileRecord):
                    log.info(f'File status for file {uploaded_zip_id} updated as File_Submission_Failure in the database')
                else:
                    log.error(f"Failed to update TRX file record in the database")
                raise Exception(f"Morpheus submission did not return a 200 status code (file={uploaded_zip_uri}, id={uploaded_zip_id})")
            if not response.json()['jobId']:
                if DbService.update_file_status(session, uploaded_zip_id, TRXFileStatusEnum.File_Submission_Failure.value, TRXFileRecord):
                    log.info(f'File status for file {uploaded_zip_id} updated as File_Submission_Failure in the database')
                else:
                    log.error(f"Failed to update TRX file record in the database")
                raise Exception(f"Morpheus submission call did not return a jobId (file={uploaded_zip_uri}, id={uploaded_zip_id})")

            return response.json()["jobId"]
        except Exception as e:
            log.error(exception_message_gen(e, f'Encountered an error submitting TRX files to Morpheus (file={uploaded_zip_uri}, id={uploaded_zip_id})'))
            return None


    @classmethod
    def check_morpheus_job_status(self, token, morpheus_job_id, uploaded_zip_id):
        headers= { 'Accept' : 'application/json',
                'Content-Type' : 'application/json',
                'X-Api-Key' : f'{token}'
                }
        api_location = "/jobs/"
        status = ""
        try:
            total_time_elapsed = 1
            timeout_limit = 900     # the limit prevents job checking from running forever in case of a stuck job on the Morpheus side
            while status != "complete" and total_time_elapsed < timeout_limit:
                if total_time_elapsed % 5 == 0:
                    log.info(f"Checking Morpheus Job Status for Morpheus Job with ID = {morpheus_job_id}")
                response = requests.get(app_config.morpheus_endpoint_url + api_location + morpheus_job_id, headers=headers)
                if not response.status_code == 200:
                    if DbService.update_file_status(session, uploaded_zip_id, TRXFileStatusEnum.Status_Request_Failure.value, TRXFileRecord):
                        log.info(f'File status for file {uploaded_zip_id} updated as Status_Request_Failure in the database (Morpheus_job id={morpheus_job_id})')
                    else:
                        log.error(f"Failed to update TRX file record in the database")
                    raise Exception(f"Morpheus job status check did not return a 200 status code (Morpheus_job id={morpheus_job_id})")
                if not response.json()['status']:
                    if DbService.update_file_status(session, uploaded_zip_id, TRXFileStatusEnum.Status_Request_Failure.value, TRXFileRecord):
                        log.info(f'File status for file {uploaded_zip_id} updated as Status_Request_Failure in the database (Morpheus_job id={morpheus_job_id})')
                    else:
                        log.error(f"Failed to update TRX file record in the database")
                    raise Exception(f"Morpheus job status check did not return a status (Morpheus_job id={morpheus_job_id})")
                status = response.json()['status']
                if status == "complete":
                    log.info(f"Morpheus job with jobId = {morpheus_job_id} is confirmed as complete")
                elif status == "failed":
                    log.error(f"Morpheus job with jobId = {morpheus_job_id} completely failed to complete successfully. See error codes for more info. Exiting.")
                    break
                elif status == "partiallycomplete":
                    log.error(f"Morpheus job with jobId = {morpheus_job_id} partially failed to complete successfully. See error codes for more info.")
                    break
                else:
                    if total_time_elapsed % 5 == 0:
                        log.info(f"Morpheus job with jobId = {morpheus_job_id} is not yet complete. [Checking status every 1 second. Reporting every 5 seconds.]")
                    time.sleep(1)
                    total_time_elapsed+=1
                    if total_time_elapsed % 60 == 0:
                        log.info(f".... Morpheus job {morpheus_job_id} has been running for {total_time_elapsed} seconds (timeout limit: {timeout_limit}) ....")
            if total_time_elapsed >= timeout_limit:
                status = "timeout"
        except Exception as e:
            log.error(exception_message_gen(e, f'Encounted an error checking for Morpheus job status (Morpheus_job id={morpheus_job_id})'))
            return

        return status


    @classmethod
    def get_morpheus_job_results(self, token, morpheus_job_id, uploaded_zip_id, task_id):
        from models.constants.file_format_types import FileFormatType
        headers= { 'Accept' : 'application/json',
                'Content-Type' : 'application/json',
                'X-Api-Key' : f'{token}'
                }
        api_location = f"/jobs/{morpheus_job_id}"
        output_files_with_inputs = {}
        error_records = []

        try:
            response = requests.get(app_config.morpheus_endpoint_url + api_location, headers=headers)
            if not response.status_code == 200:
                if DbService.update_file_status(session, uploaded_zip_id, TRXFileStatusEnum.File_Info_Request_Failure.value, TRXFileRecord):
                    log.info(f'File status for file {uploaded_zip_id} updated as File_Info_Request_Failure in the database (Morpheus_job id={morpheus_job_id})')
                else:
                    log.error(f"Failed to update TRX file record in the database")
                raise Exception(f"Morpheus output files info request for jobID={morpheus_job_id} did not return a 200 status code")
            output_files_info = response.json().get("outputFilesInfo")
            if not output_files_info:
                if DbService.update_file_status(session, uploaded_zip_id, TRXFileStatusEnum.File_Info_Request_Failure.value, TRXFileRecord):
                    log.info(f'File status for file {uploaded_zip_id} updated as File_Info_Request_Failure in the database (Morpheus_job id={morpheus_job_id})')
                else:
                    log.error(f"Failed to update TRX file record in the database")
                log.error(f"Morpheus output files info request for jobID={morpheus_job_id} returned nothing for output file information. The Morpheus job likely failed.")
        except Exception as e:
            log.error(f"Error receiving a response from Morpheus for jobID = {morpheus_job_id}")
        
        try:
            error_records = TRXErrorService.get_errors_from_morpheus(session, task_id, uploaded_zip_id, response)
            if error_records:
                log.error(f"Errors encountered by Morpheus during transcoding some of the input files.")
                if output_files_with_inputs:
                    log.warning(f"Some of the input files were transcoded into an open format output file. Conversion partiallly successful.")
                    if DbService.update_file_status(session, uploaded_zip_id, TRXFileStatusEnum.File_Conversion_Partial_Success.value, TRXFileRecord):
                        log.info(f'File status for file {uploaded_zip_id} updated as File_Conversion_Partial_Success in the database (Morpheus_job id={morpheus_job_id})')
                    else:
                        log.error(f"Failed to update TRX file record in the database")
                else:
                    log.error(f"None of the input files were transcoded into an open format output file. Conversion totally failed.")
                    if DbService.update_file_status(session, uploaded_zip_id, TRXFileStatusEnum.File_Conversion_Failure.value, TRXFileRecord):
                        log.info(f'File status for file {uploaded_zip_id} updated as File_Conversion_Failure in the database (Morpheus_job id={morpheus_job_id})')
                    else:
                        log.error(f"Failed to update TRX file record in the database")
            else:
                log.info(f"No errors encountered by Morpheus during transcoding of the input files. Conversion totally successful.")
                if DbService.update_file_status(session, uploaded_zip_id, TRXFileStatusEnum.File_Conversion_Success.value, TRXFileRecord):
                    log.info(f'File status for file {uploaded_zip_id} updated as File_Conversion_Success in the database (Morpheus_job id={morpheus_job_id})')
                else:
                    log.error(f"Failed to update TRX file record in the database")
        except Exception as e:
            log.error(exception_message_gen(e, f"Exception occurred while getting error information (Morpheus_job id={morpheus_job_id})"))

            # NOTE: if an open format file failed to be generated by Morpheus for any reason, it just won't show up in outputFilesInfo
            # If an open format file shows up in outputFilesInfo, it means that all of its inputs were fine
            # outputFilesInfo can be an empty list if nothing succeeded. If outputFIlesInfo is absent, that's an error in the API response.
        try:
            for output_file_info in output_files_info:
                if output_file_info.get("trxtype") == "media":
                    if not "signedUri" in output_file_info:
                        if DbService.update_file_status(session, uploaded_zip_id, TRXFileStatusEnum.File_Conversion_Failure.value, TRXFileRecord):
                            log.info(f'File status for file {uploaded_zip_id} updated as File_Conversion_Failure in the database (Morpheus_job id={morpheus_job_id})')
                        else:
                            log.error(f"Failed to update TRX file record in the database")
                        log.error(f"Morpheus output files info request for jobID={morpheus_job_id} returned outputFileInfo but nothing for signedUri. Output files were not successfully created.")
                    elif (
                        "filename" in output_file_info
                        and "size" in output_file_info
                        ):
                        location = output_file_info.get("location", re.match("^[^_]+", output_file_info["filename"]).group())
                        start_time = output_file_info.get("startTimeStr", str(datetime.now(timezone.utc)))    # TODO: Morpheus Bug: for a .zip with a single file, there's no start or end time
                        end_time = output_file_info.get("endTimeStr", str(datetime.now(timezone.utc)))
                        try:
                            input_files_list = output_file_info.get("associatedInputFiles", None)
                            if not input_files_list:
                                input_files_list = [response.json()["inputFilesInfo"][0]["filename"]]
                            file_name = output_file_info["filename"]
                            signed_uri = output_file_info["signedUri"]
                            start_time = parser.parse(start_time)
                            end_time = parser.parse(end_time)
                        except Exception as e:
                            log.error(exception_message_gen(e, f"Something went wrong while accessing output file info keys/values. Output file info is likely malformed. (Morpheus_job id={morpheus_job_id})"))
                            log.error("Will continue processing any additional output file infos.")
                            if DbService.update_file_status(session, uploaded_zip_id, TRXFileStatusEnum.File_Info_Request_Failure.value, TRXFileRecord):
                                log.info(f'File status for file {uploaded_zip_id} updated as File_Info_Request_Failure in the database (Morpheus_job id={morpheus_job_id})')
                            else:
                                log.error(f"Failed to update TRX file record in the database")
                            return(None, None)

                        output_file_with_type = FileFormatType(file_name).get_file_type()
                        output_file_with_type.file_info__uri = signed_uri
                        output_file_with_type.file_name = file_name
                        output_file_with_type.file_info__location = location
                        output_file_with_type.file_info__start_time = start_time
                        output_file_with_type.file_info__end_time = end_time
                        output_file_with_type.file_info__uri = signed_uri
                        output_files_with_inputs.update({output_file_with_type: input_files_list})
                    else:
                        log.error(f"Not all the required file attributes are present in the output files info. Required: startTimeStr, endTimeStr, location, filename, signedUri, size")
        except Exception as e:
            log.error(exception_message_gen(e, f"Exception occurred while getting output file infos (Morpheus_job id={morpheus_job_id})"))
        finally:
            return output_files_with_inputs


    @classmethod
    def download_output_files(self, output_files_with_inputs, morpheus_job_id, uploaded_zip_id):

        open_format_file_name = None

        open_format_files_downloaded_with_inputs = {}
        if DbService.update_file_status(session, uploaded_zip_id, TRXFileStatusEnum.Converted_File_Ready_For_Download.value, TRXFileRecord):
            log.info(f'File status for file {uploaded_zip_id} updated as Converted_File_Ready_For_Download in the database (Morpheus_job id={morpheus_job_id})')
        else:
            log.error(f"Failed to update TRX file record in the database")

        for output_open_format_file, output_open_format_inputs in output_files_with_inputs.items():

            open_format_file_name = re.sub('[^A-Za-z0-9\.\-_]+', '', output_open_format_file.file_name)

            log.info(f"Now downloading file from Morpheus with uri = {output_open_format_file.file_info__uri}")
            try:
                response = requests.get(output_open_format_file.file_info__uri , stream=True)
                if not response.status_code == 200:
                    log.error(f"Download attempt for file {output_open_format_file.file_info__uri} failed (Morpheus job id={morpheus_job_id})")
                    raise Exception("Morpheus download request did not return a 200 status code")
                if not response.content:
                    log.error(f"Download attempt for file {output_open_format_file.file_info__uri} failed (Morpheus job id={morpheus_job_id})")
                    raise Exception("Morpheus download request did not provide content")
                else:
                    with open(open_format_file_name, 'wb') as output_file:
                        output_file.write(response.content)
                    if DbService.update_file_status(session, uploaded_zip_id, TRXFileStatusEnum.Converted_Output_File_Download_Success.value, TRXFileRecord):
                        log.info(f'File status for file {uploaded_zip_id} updated as Converted_Output_File_Download_Success in the database (Morpheus_job id={morpheus_job_id})')
                    else:
                        log.error(f"Failed to update TRX file record in the database")
            except Exception as e:
                log.error(exception_message_gen(e, f"Encountered an error while downloading a file from Morpheus with signed URI = {output_open_format_file.file_info__uri} and job_id = {morpheus_job_id}"))
                log.error("Will continue trying to download any additional output files.")
            output_open_format_file.path_to_temporary_file = os.path.abspath(open_format_file_name)

            open_format_files_downloaded_with_inputs.update({output_open_format_file: output_open_format_inputs})

        return open_format_files_downloaded_with_inputs


class CaseTestifyRequestService:
    @classmethod
    def download_file_from_signed_uri(self, signed_uri):
        error_codes = []
        parsed_uri = urlparse(signed_uri)
        zip_file_name = os.path.basename(parsed_uri.path)
        zip_file_name = re.sub("(%20)+", "", zip_file_name)
        temporary_file = tempfile.NamedTemporaryFile(suffix=zip_file_name, delete=False)
        try:
            response = requests.get(signed_uri, stream=True)
            if response.status_code == 403:
                log.error(f"Attempt to download a file from signed_uri = {signed_uri} failed (response status code: {response.status_code})")
                error_codes.append(ErrorCodesEnum.ERR_INVALID_INPUT_URI)
            elif not response.status_code == 200:
                log.error(f"Attempt to download a file from signed_uri = {signed_uri} failed (response status code: {response.status_code})")
                error_codes.append(ErrorCodesEnum.ERR_BAD_SERVER_RESPONSE)
            elif not response.content:
                log.error(f"Attempt to download a file from signed_uri = {signed_uri} failed (response status code: {response.status_code}. No file content found.)")
                error_codes.append(ErrorCodesEnum.ERR_INVALID_INPUT_URI)
            else:
                with open(temporary_file.name, 'wb') as output_file:
                    output_file.write(response.content)
        except:
            log.error(f"Error fetching CaseTestify ZIP file from signed_uri")
            error_codes.append(ErrorCodesEnum.ERR_INVALID_INPUT_URI)
        if os.path.getsize(temporary_file.name) == 0:
            error_codes.append(ErrorCodesEnum.ERR_NO_VALID_FILES_IN_ZIP)

        return zip_file_name, temporary_file, error_codes