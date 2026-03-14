import json
import os
from os.path import exists
from log.logger import getAppLogger

log = getAppLogger()

# PROD_CONFIG_FILE_NAME = 'predict-server-config.json'
# TEST_CONFIG_FILE_NAME = 'predict-server-config-test.json'
# QA_CONFIG_FILE_NAME = 'predict-server-config-qa.json'
# MORPHEUS_TEST_CONFIG_FILE_NAME = 'predict-server-config-morpheus-test.json'
# MORPHEUS_CONFIG_FILE_NAME = 'predict-server-config-morpheus.json'
NNX_CONFIG_FILE_NAME = 'nnx-local-server-config.json'
# TEST_CONFIG_FILE_NAME QA_CONFIG_FILE_NAME
CURRENT_CONFIG_FILE_NAME = NNX_CONFIG_FILE_NAME


def get_config_file_folder_0():
    return os.path.join(os.getcwd(), 'config')


def get_config_file_folder_1():
    return os.path.join(os.getcwd(),  '..', 'config')


def get_config_file_folder_2():
    return os.path.join(os.getcwd(), '..', '..', 'config')


def get_config_file_location():
    path = os.path.join(get_config_file_folder_0(), CURRENT_CONFIG_FILE_NAME)
    if exists(path):
        return path
    path = os.path.join(get_config_file_folder_1(), CURRENT_CONFIG_FILE_NAME)
    if exists(path):
        return path
    path = os.path.join(get_config_file_folder_2(), CURRENT_CONFIG_FILE_NAME)
    if exists(path):
        return path
    return "<<Not Found>>"


app_config = None


class AppConfig:

    @classmethod
    def init_config(self):
        return AppConfig.get_config()

    @classmethod
    def get_config(self):
        global app_config
        if app_config == None:
            app_config = AppConfig()
        return app_config

    def __init__(self):
        # check if environment variables exist for config

        environment_variables_used = False

        if os.getenv('phoenix_server_url'):
            environment_variables_used = True

        if environment_variables_used:
            self.apex_server_url = os.getenv('apex_server_url')
            self.phoenix_server_url = os.getenv('phoenix_server_url')
            self.phoenix_username = os.getenv('phoenix_username')
            self.phoenix_password = os.getenv('phoenix_password')
            self.celery_backend_url = os.getenv('celery_backend_url')
            self.db_backend_url = os.getenv('db_backend_url')
            self.celery_broker_url = os.getenv('celery_broker_url')
            self.celery_result_backend_url = os.getenv('celery_result_backend_url')
            self.input_folder = os.getenv('input_folder')
            self.output_folder = os.getenv('output_folder')
            self.files_system_type = os.getenv('files_system_type')

            self.input_files_days_to_keep = os.getenv('input_files_days_to_keep')
            self.input_files_hours_to_keep = os.getenv('input_files_hours_to_keep')
            self.output_files_days_to_keep = os.getenv('output_files_days_to_keep')
            self.output_files_hours_to_keep = os.getenv('output_files_hours_to_keep')
            self.apex_access_token = os.getenv('apex_access_token')

            self.jwt_key = os.getenv('jwt_key')
            sport = os.getenv('server_port')

            self.azure_blob_connection_string = os.getenv('azure_blob_connection_string')
            self.azure_account_name = os.getenv('azure_account_name')
            self.azure_account_key = os.getenv('azure_account_key')
            self.azure_input_container = os.getenv('azure_input_container')
            self.azure_output_container = os.getenv('azure_output_container')

            self.morpheus_endpoint_url = os.getenv('morpheus_endpoint_url')
            self.morpheus_azure_blob_connection_string = os.getenv("morpheus_azure_blob_connection_string")
            self.morpheus_azure_account_name = os.getenv('morpheus_azure_account_name')
            self.morpheus_azure_container_name = os.getenv('morpheus_azure_container_name')
            self.morpheus_azure_account_key = os.getenv('morpheus_azure_account_key')
            self.morpheus_token = os.getenv("morpheus_token")
            self.sas_token_lifetime_in_days = os.getenv("sas_token_lifetime_in_days")

        else:
            config_file = get_config_file_location()
            if not exists(config_file):
                raise Exception(f'Config file does not exists in {config_file}')

            with open(config_file, "r") as jsonfile:
                data = json.load(jsonfile)

                self.apex_server_url = data.get('apex_server_url')
                self.phoenix_server_url = data.get('phoenix_server_url')
                self.phoenix_username = data.get('phoenix_username')
                self.phoenix_password = data.get('phoenix_password')
                self.celery_backend_url = data.get('celery_backend_url')
                self.db_backend_url = data.get('db_backend_url')
                self.celery_broker_url = data.get('celery_broker_url')
                self.celery_result_backend_url = data.get('celery_result_backend_url')
                self.input_folder = data.get('input_folder')
                self.output_folder = data.get('output_folder')
                self.files_system_type = data.get('files_system_type')

                self.input_files_days_to_keep = data.get('input_files_days_to_keep')
                self.input_files_hours_to_keep = data.get('input_files_hours_to_keep')
                self.output_files_days_to_keep = data.get('output_files_days_to_keep')
                self.output_files_hours_to_keep = data.get('output_files_hours_to_keep')
                self.apex_access_token = data.get('apex_access_token')

                self.jwt_key = data.get('jwt_key')
                sport = data.get('server_port')

                self.azure_blob_connection_string = data.get('azure_blob_connection_string')
                self.azure_account_name = data.get('azure_account_name')
                self.azure_account_key = data.get('azure_account_key')
                self.azure_input_container = data.get('azure_input_container')
                self.azure_output_container = data.get('azure_output_container')

                self.morpheus_endpoint_url = data.get('morpheus_endpoint_url')
                self.morpheus_azure_blob_connection_string = data.get('morpheus_azure_blob_connection_string')
                self.morpheus_azure_account_name = data.get('morpheus_azure_account_name')
                self.morpheus_azure_container_name = data.get('morpheus_azure_container_name')
                self.morpheus_azure_account_key = data.get('morpheus_azure_account_key')
                self.morpheus_token = data.get("morpheus_token")
                self.sas_token_lifetime_in_days = data.get("sas_token_lifetime_in_days")

            if not self.apex_server_url or self.apex_server_url.strip() == '':
                raise ValueError("Apex Server Url is required")
            else:
                log.debug(f"apex_server_url: {self.apex_server_url}")

            if not self.phoenix_server_url or self.phoenix_server_url.strip() == '':
                raise ValueError("Phoenix Server Url is required")
            else:
                log.debug(f"phoenix_server_url: {self.phoenix_server_url}")

            if not self.phoenix_username or self.phoenix_username.strip() == '':
                raise ValueError("Phoenix Username is required")
            else:
                log.debug(f"phoenix_username: {self.phoenix_username}")

            if not self.phoenix_password or self.phoenix_password.strip() == '':
                raise ValueError("Phoenix Password is required")
            else:
                log.debug(f"phoenix_password has been specified")

            if not self.celery_backend_url or self.celery_backend_url.strip() == '':
                raise ValueError("Celery Backend Url is required")
            else:
                log.debug(f"celery_backend_url: {self.celery_backend_url}")

            if not self.celery_broker_url or self.celery_broker_url.strip() == '':
                raise ValueError("Celery Broker Url is required")
            else:
                log.debug(f"celery_broker_url: {self.celery_broker_url}")

            if not self.celery_result_backend_url or self.celery_result_backend_url.strip() == '':
                raise ValueError("Celery Result Backend Url is required")
            else:
                log.debug(f"celery_result_backend_url: {self.celery_result_backend_url}")

            if not self.db_backend_url or self.db_backend_url.strip() == '':
                raise ValueError("DB Backend Url is required")
            else:
                log.debug(f"db_backend_url: {self.db_backend_url}")

            if not self.input_folder or self.input_folder.strip() == '':
                raise ValueError("Input Folder is required")
            else:
                log.debug(f"input_folder: {self.input_folder}")

            if not self.output_folder or self.output_folder.strip() == '':
                raise ValueError("Output Folder is required")
            else:
                log.debug(f"output_folder: {self.output_folder}")

            if not self.files_system_type or self.files_system_type.strip() == '':
                raise ValueError("Files System Type is required")
            else:
                log.debug(f"files_system_type: {self.files_system_type}")

            if not self.jwt_key or self.jwt_key.strip() == '':
                raise ValueError("JWT Key is required")
            else:
                log.debug(f"jwt_key: {self.jwt_key}")

            if not sport or sport.strip() == '':
                raise ValueError("Server Port is required")

            if sport.isnumeric() != True:
                raise ValueError("Server Port should be valid number")

            self.server_port = int(sport)

            if self.server_port < 0:
                raise ValueError("Server Port should be greater than Zero")

            if not self.apex_access_token or self.apex_access_token.strip() == '':
                raise ValueError("Apex Access Token is required")
            else:
                log.debug(f"apex_access_token: {self.apex_access_token}")

            if not self.morpheus_endpoint_url or self.morpheus_endpoint_url.strip() == '':
                raise ValueError("Morpheus Endpoint URL is required")
            else:
                log.debug(f"morpheus_endpoint_url: {self.morpheus_endpoint_url}")

            if not self.morpheus_azure_blob_connection_string or self.morpheus_azure_blob_connection_string.strip() == '':
                raise ValueError("Morpheus Azure Blob Storage Connection String is required")
            else:
                log.debug(f"morpheus_azure_blob_connection_string: {self.morpheus_azure_blob_connection_string}")

            if not self.morpheus_azure_account_name or self.morpheus_azure_account_name.strip() == '':
                raise ValueError("Morpheus Azure Account Name is required")
            else:
                log.debug(f"morpheus_azure_account_name: {self.morpheus_azure_account_name}")

            if not self.morpheus_azure_container_name or self.morpheus_azure_container_name.strip() == '':
                raise ValueError("Morpheus Azure Container name is required")
            else:
                log.debug(f"morpheus_azure_container_name: {self.morpheus_azure_container_name}")

            if not self.morpheus_azure_account_key or self.morpheus_azure_account_key.strip() == '':
                raise ValueError("Morpheus Azure Account Key is required")
            else:
                log.debug(f"morpheus_azure_account_key: {self.morpheus_azure_account_key}")

            if not self.morpheus_token or self.morpheus_token.strip() == '':
                raise ValueError("Morpheus seed token is required")
            else:
                log.debug(f"morpheus_token: {self.morpheus_token}")

            if not self.sas_token_lifetime_in_days:
                raise ValueError("SAS Token Lifetime is required")
            else:
                log.debug(f"sas_token_lifetime_in_days: {self.sas_token_lifetime_in_days}")
