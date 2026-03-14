# -*- coding: utf-8 -*-
"""
Created on Sat Oct 22 18:47:18 2022

@author: LiliyaPetrushina
"""

# curl -X 'POST' 'https://phoenix-ondemand-usls.asr-cloud.stenograph.com/login' -H 'accept: application/json' -H 'Content-Type: application/json' -d '{"username":"<user_name>","password": "<password>"}
 
 
# curl -X 'POST' 'https://phoenix-ondemand-usls.asr-cloud.stenograph.com/submit?skip_qac=false&skip_pp=false&skip_speaker_id=false&requested_payload=0' -H 'Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJ1c2VyX25hbWUiOiJtYXhzY3JpYmVfdGVzdGluZ0BzdGVub2dyYXBoLXRlc3RpbmcuY29tIiwiZXhwaXJlcyI6MTY2NjY2MjY3My4yMjI0ODg2fQ.LuKtSGmcdW-QIHGLnWJUK5rTYCbN267cCC5mPiTkFOI'  -F 'upload_file=@sample3.mp3;type=audio/mpeg'

import requests
from os.path import exists
import time


endpoint_url = "https://phoenix-ondemand-usls.asr-cloud.stenograph.com"
assigned_username = "usls_client@stenograph.com"
assigned_password = "Testing926@"

def login(username, password):
    headers = { 'Content-Type' : 'application/json' }
    payload = { 'username' : username, 'password' : password }
    api_location = "/login"

    try:
        response = requests.post(endpoint_url + api_location, json = payload, headers = headers)
        if response.status_code == 200 and response.json()['is_success'] and response.json()['data']['token']:
            token = response.json()['data']['token']
            return token
        else:
            raise RuntimeError("Login credentials were not accepted")
    except RuntimeError as error:
        print(str(error))

    return None

def submit_wav_file(location_of_test_audio_wav_file, token):
    if not token:
        token = login(assigned_username, assigned_password)

    if exists(location_of_test_audio_wav_file):
        audio_file_name = location_of_test_audio_wav_file.split("/")[-1]
        fo = open(location_of_test_audio_wav_file, "rb")
        files= {"upload_file": (audio_file_name, fo, "audio/wav")}
        
        headers_with_auth_file_upload = { 'Authorization': f'Bearer {token}' }
        api_location = "/submit"
        querystring = "?skip_qac=False&skip_pp=False&skip_speaker_id=False&requested_payload=0"

        try:
            response = requests.post(endpoint_url + api_location + querystring , files=files, headers=headers_with_auth_file_upload)
            if response.status_code == 200 and response.json()['is_success'] and response.json()['data'] and response.json()['data']["task_id"]:
                task_id = response.json()['data']["task_id"]
                return task_id
            else:
                return RuntimeError("file submission failed")
        except RuntimeError as error:
            print(str(error))
    else:
        print("invalid audio file location")
    return None

def status(task_id, token):
    if not token:
        token = login(assigned_username, assigned_password)

    headers_with_auth = { 'Content-Type' : 'application/json', 'Authorization': f'Bearer {token}' }
    api_location = "/status"
    querystring = f"?task_id={task_id}"
    try:
        response = requests.get(endpoint_url + api_location + querystring, headers=headers_with_auth)
        if response.status_code == 200 and response.json()['is_success'] and response.json()['data']:
            status = response.json()['data']
            return status
        else:
            raise RuntimeError("Error encountered checking status of task")
    except RuntimeError as error:
        print(str(error))
    return None
    
def download(task_id, token, file_destination_path):
    if not token:
        token = login(assigned_username, assigned_password)
    headers_with_auth = { 'Content-Type' : 'application/json', 'Authorization': f'Bearer {token}' }
    api_location = "/download"
    querystring = f"?task_id={task_id}"
   
    try:
        response = requests.get(endpoint_url + api_location + querystring, headers=headers_with_auth)
        if response.status_code == 200:
            output_zip_file_actual_contents = response.content
            with open(file_destination_path, "wb+") as downloaded_zip_file:
                downloaded_zip_file.write(output_zip_file_actual_contents)
        else:
            raise RuntimeError("Transcription download failed")
    except RuntimeError as error:
        print(str(error))
        
def main():
    location_of_wav_file = "../../data/test_data/example.wav"
    token = login(assigned_username, assigned_password)
    print("token:", token)
    task_id = submit_wav_file(location_of_wav_file, token)
    print("task_id:", task_id)
    task_status = status(task_id, token)
    print("task_status:", task_status)
    print("waiting 15 seconds")
    time.sleep(15)
    task_status = status(task_id, token)
    print("task_status:", task_status)
    download(task_id, token, "download.zip")
    print("downloaded transcription files in download.zip")
    

if __name__ == "__main__":
    main()

    
