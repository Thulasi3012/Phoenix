from os import access
import time
import jwt
from auth.auth_handler import JWTBearer
from config.config import AppConfig
from log.logger import getAppLogger
from models.common.framework_models import ReturnModel
from models.input.login_input_model import LoginInputModel
from models.output.login_output_model import LoginOutputModel
from services.apex_service import ApexService
from services.db_service import get_celery_db_session, DbService
import re

app_config = AppConfig.get_config()
log = getAppLogger()

class AuthService:    
    @classmethod
    def do_login(self,form_data: LoginInputModel) -> ReturnModel[LoginOutputModel]:
        try:
            useAccessKey = False
            if form_data.access_key != None:
                useAccessKey = True
            else:
                if form_data.username != None and form_data.password != None:
                    useAccessKey = False
                else:
                    return ReturnModel[LoginOutputModel].error(f'Either Username / Password or Access Key should be provided to access the service', create_log=True)
            
            expires = time.time() + (2 * 24 * 60 * 60)
            
            if useAccessKey:
                if not AuthService.verify_access_key_as_PKC(form_data.access_key):
                    return ReturnModel[LoginOutputModel].error(f'Provided Access Key is not acceptable', "Invalid PKC provided", create_log=True)
                user_obj = { 'user_name' : form_data.access_key, 'expires' : expires}
            else:
                login_details = ApexService.do_login(form_data.username.strip(), form_data.password.strip())
                if "apex_token" not in login_details:
                    log.error("Apex token not returned by Apex")
                    log.error(login_details["friendly_message"])
                    return ReturnModel[LoginOutputModel].error("Invalid login credentials, please check and try again", create_log=True)
                user_obj = { 'user_name' : form_data.username, 'expires' : expires, 'apex_token' : login_details["apex_token"] }

            user_token = JWTBearer.generate_jwt(user_obj)
            return ReturnModel[LoginOutputModel].success(LoginOutputModel(user_token, expires))

        except Exception as e:
            log.error(str(e))
            return ReturnModel[LoginOutputModel].error('Unexpected error when logging into Phoenix on Demand, please try again', create_log=True)
    
    @classmethod
    def verify_access_key_as_PKC(self, access_key):
        if access_key:
            if AuthService.is_valid_PKC_format(access_key):
                try:
                    db_session = get_celery_db_session()
                    pkc_is_on_denylist = DbService.is_pkc_on_denylist(db_session, access_key)
                except Exception as e:
                    raise e
                finally:
                    db_session.close()
                if not pkc_is_on_denylist:
                    return True
        return False

    @classmethod
    def is_valid_PKC_format(self, pkc):
        # The format is XXXX-XXXX-XX, where X is uppercase alphanumeric character
        if re.search('^[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{2}$', pkc):
            return True
        else:
            return False
        

    @classmethod
    def decode_token(self, token):
        log.info("Now decoding provided token and validating it")
        try:
            token_information = jwt.decode(token, app_config.jwt_key, algorithms="HS256")
            if "user_name" not in token_information:
                log.error("No user_name value was encoded into the token. This is not a valid token.")
                return None
            if "expires" not in token_information:
                log.error("No expires value was encoded into the token. This is not a valid token.")
                return None
            if token_information["expires"] < time.time():
                log.error("The provided token has expired. This is not a valid token anymore.")
                return None
            return token_information
        except Exception as e:
            log.error("The token provided could not be successfully decoded. This is not a valid token")
            log.error(f"The following exception was encountered when decoding the provided token: {str(e)}")
            return None

        