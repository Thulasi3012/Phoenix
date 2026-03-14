from genericpath import exists
from time import sleep
from fastapi.testclient import TestClient
from api import api_app
import zipfile
import os

client = TestClient(api_app)
location_of_test_audio_wav_file = "../data/test_data/example.wav"
location_of_expected_phoenix_plaintext_for_wav_file = "../data/test_data/example.txt"
location_of_expected_phoenix_json_for_wav_file = "../data/test_data/example.json"

location_of_test_audio_mp3_file = "../data/test_data/example2.mp3"
location_of_expected_phoenix_plaintext_for_mp3_file = "../data/test_data/example2.txt"
location_of_expected_phoenix_json_for_mp3_file = "../data/test_data/example2.json"

location_of_test_audio_m4a_file = "../data/test_data/example4.m4a"
location_of_expected_phoenix_plaintext_for_m4a_file = "../data/test_data/example4.txt"
location_of_expected_phoenix_json_for_m4a_file = "../data/test_data/example4.json"

location_of_test_zip_file = "../data/test_data/example3.zip"
location_of_downloaded_zip_file = "../data/test_data/download.zip"
extraction_point = "../data/output/extraction"

def test_invalid_login():
    headers = { 'Content-Type' : 'application/json' }
    pload = {'username':'dummy_1223' ,'password':'dummy_1223'}
    response = client.post("/login",json=pload,verify=False, headers=headers)
    assert response.status_code == 200
    assert response.json()['is_success'] == False

def test_single_file_task_flow_wav():
    #login
    headers = { 'Content-Type' : 'application/json' }
    pload = {'username':'maaagency1@maaagency1.sgqatest.com' ,'password':'Agency1234!'}
    response = client.post("/login",json=pload,verify=False, headers=headers)
    assert response.status_code == 200
    assert response.json()['is_success'] == True    
    assert response.json()['data']['token'] != None
    tk = response.json()['data']['token']

    headers_with_auth = { 'Content-Type' : 'application/json', 'Authorization': f'Bearer {tk}' }
    headers_with_auth_file_upload = { 'Authorization': f'Bearer {tk}' }

    assert exists(location_of_test_audio_wav_file)
    
    fo = open(location_of_test_audio_wav_file, "rb")
    files= {"upload_file": ("example.wav", fo, "audio/wav")}
    
    #create request
    response = client.post("/submit", files=files, verify=False, headers=headers_with_auth_file_upload)
    assert response.status_code == 200
    assert response.json()['is_success'] == True    
    assert response.json()['data'] != None
    task_id = response.json()['data']["task_id"]

    #check status
    response = client.get(f"/status?task_id={task_id}",verify=False, headers=headers)
    assert response.status_code != 200
    
    response = client.get(f"/status?task_id={task_id}",verify=False, headers=headers_with_auth)
    assert response.status_code == 200
    assert response.json()['is_success'] == True
    assert response.json()['data'] != None
    assert response.json()['data'][0]["current_status"] in ["Audio_Uploaded", "Transcription_In_Progress"]
    
    sleep(60)
    
    response = client.get(f"/status?task_id={task_id}",verify=False, headers=headers_with_auth)
    assert response.status_code == 200
    assert response.json()['is_success'] == True
    assert response.json()['data'] != None
    assert response.json()['data'][0]["current_status"] == "Transcription_Completed"

    response = client.get(f"/download?task_id={task_id}",verify=False, headers=headers_with_auth)
    assert response.status_code == 200
    
    output_zip_file_actual_contents = response.content
    with open(location_of_downloaded_zip_file, "wb+") as downloaded_zip_file:
        downloaded_zip_file.write(output_zip_file_actual_contents)

    text_file_expected_contents = open(location_of_expected_phoenix_plaintext_for_wav_file, "rb").read()
    json_file_expected_contents = open(location_of_expected_phoenix_json_for_wav_file, "rb").read()

    with zipfile.ZipFile(location_of_downloaded_zip_file, 'r') as zip_file:
        for member in zip_file.infolist():
            extracted_file_location = zip_file.extract(member, extraction_point)
            file_actual_contents = open(extracted_file_location, "rb").read()
            file_extension = extracted_file_location.split(".")[-1]
            
            if file_extension == "txt":
                assert file_actual_contents == text_file_expected_contents
            else:
                assert file_actual_contents == json_file_expected_contents
            os.remove(extracted_file_location)
    os.remove(location_of_downloaded_zip_file)        
    
def test_single_file_task_flow_mp3():
    #login
    headers = { 'Content-Type' : 'application/json' }
    pload = {'username':'maaagency1@maaagency1.sgqatest.com' ,'password':'Agency1234!'}
    response = client.post("/login",json=pload,verify=False, headers=headers)
    assert response.status_code == 200
    assert response.json()['is_success'] == True    
    assert response.json()['data']['token'] != None
    tk = response.json()['data']['token']

    headers_with_auth = { 'Content-Type' : 'application/json', 'Authorization': f'Bearer {tk}' }
    headers_with_auth_file_upload = { 'Authorization': f'Bearer {tk}' }

    assert exists(location_of_test_audio_mp3_file)
    
    fo = open(location_of_test_audio_mp3_file, "rb")
    files={"upload_file": ("example2.mp3", fo, "audio/mpeg")}
    
    #create request
    response = client.post("/submit",files=files, verify=False, headers=headers_with_auth_file_upload)
    assert response.status_code == 200
    assert response.json()['is_success'] == True    
    assert response.json()['data'] != None
    task_id = response.json()['data']["task_id"]

    #check status
    response = client.get(f"/status?task_id={task_id}",verify=False, headers=headers)
    assert response.status_code != 200
    
    response = client.get(f"/status?task_id={task_id}",verify=False, headers=headers_with_auth)
    print(response)
    assert response.status_code == 200
    assert response.json()['is_success'] == True
    assert response.json()['data'] != None
    assert response.json()['data'][0]["current_status"] in ["Audio_Uploaded", "Transcription_In_Progress"]
    
    sleep(60)
    
    response = client.get(f"/status?task_id={task_id}",verify=False, headers=headers_with_auth)
    assert response.status_code == 200
    assert response.json()['is_success'] == True
    assert response.json()['data'] != None
    assert response.json()['data'][0]["current_status"] == "Transcription_Completed"

    response = client.get(f"/download?task_id={task_id}",verify=False, headers=headers_with_auth)
    assert response.status_code == 200
    
    output_zip_file_actual_contents = response.content
    with open(location_of_downloaded_zip_file, "wb+") as downloaded_zip_file:
        downloaded_zip_file.write(output_zip_file_actual_contents)

    text_file_expected_contents = open(location_of_expected_phoenix_plaintext_for_mp3_file, "rb").read()
    json_file_expected_contents = open(location_of_expected_phoenix_json_for_mp3_file, "rb").read()

    with zipfile.ZipFile(location_of_downloaded_zip_file, 'r') as zip_file:
        for member in zip_file.infolist():
            extracted_file_location = zip_file.extract(member, extraction_point)
            file_actual_contents = open(extracted_file_location, "rb").read()
            file_extension = extracted_file_location.split(".")[-1]
            
            if file_extension == "txt":
                assert file_actual_contents == text_file_expected_contents
            else:
                assert file_actual_contents == json_file_expected_contents
            os.remove(extracted_file_location)
    os.remove(location_of_downloaded_zip_file)    

def test_single_file_task_flow_m4a():
    #login
    headers = { 'Content-Type' : 'application/json' }
    pload = {'username':'maaagency1@maaagency1.sgqatest.com' ,'password':'Agency1234!'}
    response = client.post("/login",json=pload,verify=False, headers=headers)
    assert response.status_code == 200
    assert response.json()['is_success'] == True    
    assert response.json()['data']['token'] != None
    tk = response.json()['data']['token']

    headers_with_auth = { 'Content-Type' : 'application/json', 'Authorization': f'Bearer {tk}' }
    headers_with_auth_file_upload = { 'Authorization': f'Bearer {tk}' }

    assert exists(location_of_test_audio_m4a_file)
    
    fo = open(location_of_test_audio_m4a_file, "rb")
    files={"upload_file": ("example4.m4a", fo, "audio/mpeg")}
    
    #create request
    response = client.post("/submit",files=files, verify=False, headers=headers_with_auth_file_upload)
    assert response.status_code == 200
    assert response.json()['is_success'] == True    
    assert response.json()['data'] != None
    task_id = response.json()['data']["task_id"]

    #check status
    response = client.get(f"/status?task_id={task_id}",verify=False, headers=headers)
    assert response.status_code != 200
    
    response = client.get(f"/status?task_id={task_id}",verify=False, headers=headers_with_auth)
    assert response.status_code == 200
    assert response.json()['is_success'] == True
    assert response.json()['data'] != None
    assert response.json()['data'][0]["current_status"] in ["Audio_Uploaded", "Transcription_In_Progress"]
    
    sleep(60)
    
    response = client.get(f"/status?task_id={task_id}",verify=False, headers=headers_with_auth)
    assert response.status_code == 200
    assert response.json()['is_success'] == True
    assert response.json()['data'] != None
    assert response.json()['data'][0]["current_status"] == "Transcription_Completed"

    response = client.get(f"/download?task_id={task_id}",verify=False, headers=headers_with_auth)
    assert response.status_code == 200
    
    output_zip_file_actual_contents = response.content
    with open(location_of_downloaded_zip_file, "wb+") as downloaded_zip_file:
        downloaded_zip_file.write(output_zip_file_actual_contents)

    text_file_expected_contents = open(location_of_expected_phoenix_plaintext_for_m4a_file, "rb").read()
    json_file_expected_contents = open(location_of_expected_phoenix_json_for_m4a_file, "rb").read()

    with zipfile.ZipFile(location_of_downloaded_zip_file, 'r') as zip_file:
        for member in zip_file.infolist():
            extracted_file_location = zip_file.extract(member, extraction_point)
            file_actual_contents = open(extracted_file_location, "rb").read()
            file_extension = extracted_file_location.split(".")[-1]
            
            if file_extension == "txt":
                assert file_actual_contents == text_file_expected_contents
            else:
                assert file_actual_contents == json_file_expected_contents
            os.remove(extracted_file_location)
    os.remove(location_of_downloaded_zip_file)    




def test_multi_file_task_flow():
    #login
    headers = { 'Content-Type' : 'application/json' }
    pload = {'username':'maaagency1@maaagency1.sgqatest.com' ,'password':'Agency1234!'}
    response = client.post("/login",json=pload,verify=False, headers=headers)
    assert response.status_code == 200
    assert response.json()['is_success'] == True    
    assert response.json()['data']['token'] != None
    tk = response.json()['data']['token']

    headers_with_auth = { 'Content-Type' : 'application/json', 'Authorization': f'Bearer {tk}' }
    headers_with_auth_file_upload = { 'Authorization': f'Bearer {tk}' }

    assert exists(location_of_test_zip_file)
    
    fo = open(location_of_test_zip_file, "rb")
    files={"upload_file": ("example.zip", fo, "application/zip")}
    
    #create request
    response = client.post("/submit",files=files, verify=False, headers=headers_with_auth_file_upload)
    assert response.status_code == 200
    assert response.json()['is_success'] == True    
    assert response.json()['data'] != None
    task_id = response.json()['data']["task_id"]

    #check status
    response = client.get(f"/status?task_id={task_id}",verify=False, headers=headers)
    assert response.status_code != 200
    
    response = client.get(f"/status?task_id={task_id}",verify=False, headers=headers_with_auth)
    assert response.status_code == 200
    assert response.json()['is_success'] == True
    assert response.json()['data'] != None
    for index in range(0, 4):
        assert response.json()['data'][index]["current_status"] in ["Audio_Uploaded", "Transcription_In_Progress"]
    
    sleep(200)
    
    response = client.get(f"/status?task_id={task_id}",verify=False, headers=headers_with_auth)
    assert response.status_code == 200
    assert response.json()['is_success'] == True
    assert response.json()['data'] != None
    for index in range(0, 4):
        assert response.json()['data'][index]["current_status"] == "Transcription_Completed"

    response = client.get(f"/download?task_id={task_id}",verify=False, headers=headers_with_auth)
    assert response.status_code == 200
    
    output_zip_file_actual_contents = response.content
    with open(location_of_downloaded_zip_file, "wb+") as downloaded_zip_file:
        downloaded_zip_file.write(output_zip_file_actual_contents)

    text_file_expected_contents = open(location_of_expected_phoenix_plaintext_for_wav_file, "rb").read()
    json_file_expected_contents = open(location_of_expected_phoenix_json_for_wav_file, "rb").read()

    with zipfile.ZipFile(location_of_downloaded_zip_file, 'r') as zip_file:
        for member in zip_file.infolist():
            extracted_file_location = zip_file.extract(member, extraction_point)
            file_actual_contents = open(extracted_file_location, "rb").read()
            file_extension = extracted_file_location.split(".")[-1]
            if file_extension == "txt":
                assert file_actual_contents == text_file_expected_contents
            else:
                assert file_actual_contents == json_file_expected_contents
            os.remove(extracted_file_location)
    os.remove(location_of_downloaded_zip_file)        
    
    


