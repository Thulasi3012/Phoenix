import requests
from config.config import AppConfig
from log.logger import getAppLogger
from models.db.records import TaskRecord
from typing import List
import socket
from services.task_record_service import TaskRecordService
from sqlalchemy.orm import Session
import math
from models.constants.payload_types import PayloadTypesEnum

config = AppConfig.get_config()
log = getAppLogger()

class ApexService:
    @classmethod
    def do_login(self, user_name: str, password : str) -> str:
        try:
            headers = { 'Content-Type' : 'application/json' }
            payload = { 'username' : user_name, 'password' : password }
            r = requests.post(config.apex_server_url + '/api/v1/account/login', json = payload, headers=headers)

            if (r.status_code != 200):
                log.error(f"Apex Login failed with status code: {r.status_code} and response content: {r.content}")
                return { "friendly_message" : "Apex login server is malfunctioning" }
            
            j = r.json()
            if not j['isSuccess']:
                friendly_message = j['errorHolder']['friendlyMessage']
                internal_error_message = j['errorHolder']['internalErrorMessage']
                log.error(f"""Apex login was not successful, but responded with status code 200,
                            friendly_message = {friendly_message}
                            internal_error_message = {internal_error_message}
                        """)
                return { "friendly_message" : friendly_message }

            if j['model']:
                return { "apex_token" :  j['model']['token'] }
        except  Exception as e:
            log.error(f' Unexpected error when logging in to apex for user - {user_name} error -{str(e)}')
            return { "friendly_message" : "Error encountered while interacting with Apex login server" }

    @classmethod
    def check_access_key(self, access_key: str) -> bool:
        try:
            headers = { 'Content-Type' : 'application/json' , 'AccessKey' : access_key }
            
            r = requests.get(config.apex_server_url + '/api/v1/maxscribe/maxscribeping', headers=headers)

            if (r.status_code != 200):
                return False
            
            j = r.json()

            if not j['isSuccess']:
                return False

            m = j['model']
            
            if not m:
                return False
            
            return True

        except  Exception as e:
            log.error(f' Unexpected error when confirming accesskey in apex - error -{str(e)}')
            return None

    @classmethod
    def call_apex_billing_api(self, action : str, api_location : str , headers : dict, payload : dict, error_message : str):
        try:
            if action == "POST":
                r = requests.post(config.apex_server_url + api_location, json = payload, headers=headers)
            elif action == "PUT":
                r = requests.put(config.apex_server_url + api_location, json = payload, headers=headers)
            elif action == "GET":
                r = requests.get(config.apex_server_url + api_location, json = payload, headers=headers)
            else:
                return False
            
            if (r.status_code != 200):
                log.error(f'call was unsuccessful: {r.content}')
                return False
            j = r.json()
            if not j['isSuccess']:
                log.error(f'call was unsuccessful: {r.content}')
                return False
            return True
        except Exception as e:
            log.error(f' {error_message} - {str(e)}')
            return False

    @classmethod
    def submit_job_info(self, session : Session, task_record: TaskRecord, file_info_collection) -> bool:
        apex_token = str(task_record.apex_token)
        task_id = str(task_record.task_id)
        headers = { 'Content-Type' : 'application/json', 'Authorization': f'Bearer {apex_token}' } 
        files_section_of_payload = []
        for file_with_info in file_info_collection:
            relevant_information = dict()
            relevant_information["fileLocation"] = str(file_with_info.file_info__uri)
            relevant_information["fileName"] = str(file_with_info.file_info__file_name)
            relevant_information["audioSeconds"] = math.floor(float(file_with_info.file_info__length))
            files_section_of_payload.append(relevant_information)
        payload = {
                    "customerPkc" : "0",
                    "TaskId": task_id,
                    "audioGuid": task_id,
                    "computerName": socket.gethostname(),
                    "jobCreatedDateTime": str(task_record.creation_time.strftime("%Y-%m-%dT%H:%M:%SZ")),
                    "maxscribeJobName": str(task_record.original_upload_file_name),
                    "files": files_section_of_payload
        }
        api_location = '/api/v1/Maxscribe/createmaxscribejobfromasr'
        try:
            log.info("Calling Apex, API location = {0}, header = {1} payload = {2}".format(config.apex_server_url + api_location, headers, payload))
            r = requests.post(config.apex_server_url + api_location, json = payload, headers=headers)
            if (r.status_code != 200):
                log.error(f'call to Apex was unsuccessful: {r.content}')
                return False
            j = r.json()
            if not j['isSuccess']:
                log.error(f'call was unsuccessful: {r.content}')
                return False
            log.info(f'Apex call was successful, received the following response: {j}')

            apex_job_order_id = j["model"]["orders"][0]["maxscribeJobOrderId"]
            apex_job_file_ids = dict()
            for file in j["model"]["files"]:
                file_name = file["fileName"]
                job_file_id = file["maxscribeJobFileId"]
                apex_job_file_ids[file_name] = job_file_id
            
            apex_audio_guid = j['model']['audioGuid']
            apex_job_id = j['model']['maxscribeJobId']
            apex_job_name = j['model']['maxscribeJobName']

            TaskRecordService.set_billing_information_for_task(session, task_record.task_id, apex_job_order_id, apex_job_file_ids, apex_audio_guid, apex_job_id, apex_job_name)
            return True
        except Exception as e:
            log.error(f' {"error submitting job info to Apex"} - {str(e)}')
            return False

    @classmethod
    def update_job_status_as_complete(self, apex_token : str, apex_job_order_id : str, message : str) -> bool:
        headers = { 'Content-Type' : 'application/json', 'Authorization': f'Bearer {apex_token}' } 
        payload = {
                    "maxscribeJobOrderId": apex_job_order_id,
                    "message": message
                }
        api_location = "/api/v1/Maxscribe/UpdateMaxscribeJobOrderStatusAsProcessingCompleted"
        return ApexService.call_apex_billing_api("POST", api_location, headers, payload, "Unexpected error when updating job/task completion status in Apex")

    @classmethod
    def update_job_status_as_error(self, apex_token : str, apex_job_order_id : str, message : str) -> bool:
        headers = { 'Content-Type' : 'application/json', 'Authorization': f'Bearer {apex_token}' } 
        payload = {
                    "maxscribeJobOrderId": apex_job_order_id,
                    "message": message
                }
        api_location = "/api/v1/Maxscribe/UpdateMaxscribeJobOrderStatusAsError"
        return ApexService.call_apex_billing_api("POST", api_location, headers, payload, "Unexpected error when setting job/task error status in Apex")

    @classmethod
    def update_file_status_as_complete(self, apex_token : str, apex_job_file_id : int, plain_path : str, encrypted_json_path : str, decrypted_json_path : str, message : str) -> bool:
        headers = { 'Content-Type' : 'application/json', 'Authorization': f'Bearer {apex_token}' } 
        payload = {
                    "maxscribeJobFileId": str(apex_job_file_id),
                    "plainTranscriptFilePath": str(plain_path),
                    "encryptedJsonFilePath": str(encrypted_json_path),
                    "decryptedJsonFilePath": str(decrypted_json_path),
                    "message": str(message),
                }
        api_location = "/api/v1/Maxscribe/UpdateMaxscribeJobFileStatusAsComplete"
        return ApexService.call_apex_billing_api("POST", api_location, headers, payload, "Unexpected error when setting file completion status in Apex")
          
    @classmethod
    def update_file_status_as_error(self, apex_token : str, apex_job_file_id : int, message : str) -> bool:
        headers = { 'Content-Type' : 'application/json', 'Authorization': f'Bearer {apex_token}' } 
        payload = {
                    "maxscribeJobFileId": str(apex_job_file_id),
                    "message": str(message)
                }
        api_location = "/api/v1/Maxscribe/UpdateMaxscribeJobFileStatusAsError"
        return ApexService.call_apex_billing_api("POST", api_location, headers, payload, "Unexpected error when setting file error status in Apex")
    
    @classmethod
    def update_file_status_as_processing(self, apex_token : str, apex_job_file_id : int, message : str) -> bool:
        headers = { 'Content-Type' : 'application/json', 'Authorization': f'Bearer {apex_token}' } 
        payload = {
                    "maxscribeJobFileId": str(apex_job_file_id),
                    "message": str(message)
                }
        api_location = "/api/v1/Maxscribe/UpdateMaxscribeJobFileStatusAsProcessing"
        return ApexService.call_apex_billing_api("POST", api_location, headers, payload, "Unexpected error when setting file processing status in Apex")

    @classmethod
    def should_track_billing_in_apex(self, requested_payload : int):
        if requested_payload in [
                                PayloadTypesEnum.Payload_NoAudioNoPlaintextUnencryptedJson.value,
                                PayloadTypesEnum.Payload_TRX_SgmcaAudioNoPlaintextEncryptedJson.value
                                ]:
            return False
        elif config.files_system_type == "file":
            return False
        return True