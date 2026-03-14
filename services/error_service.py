from services.db_service import DbService, get_celery_db_session
from log.logger import getAppLogger
from config.config import AppConfig
from sqlalchemy.orm import Session
from models.db.records import TRXFileRecord
from models.constants.error_codes import ErrorCodesEnum

log = getAppLogger()
app_config = AppConfig.get_config()
session = get_celery_db_session()

class TRXErrorService:

    @classmethod
    def get_errors_from_morpheus(self, session: Session, task_id: str, zip_file_id: str, response_json):
        error_records = []
        trx_zip_for_task = DbService.get_file_record_for_file_id(session, zip_file_id, TRXFileRecord)
        job_input_filename = trx_zip_for_task.input_file_original_name
        job_errors = response_json.json()["errors"]
        container_file_id = ""
        error_file_id = None
        if job_errors:
            for error in job_errors:
                zip_file_error = True
                input_file_error = True
                error_info = {}
                error_code = error.get("errorCode", "")
                if not error_code:
                    error_code = error.get("Error", "UNEXPECTED ERROR FORMAT")     # TODO: Morpheus Bug: apparently some errors follow a different format
                error_message = error.get("errorMessage", "")
                if not error_message:
                    error_message = error.get("Cause", "UNEXPECTED ERROR FORMAT")     # TODO: Morpheus Bug: apparently some errors follow a different format
                files_with_error = error.get("inputFilenames", "")
                if not files_with_error:
                    input_file_error = False
                    error_file_id = zip_file_id
                    files_with_error = [job_input_filename]
                else:
                    zip_file_error = False
                for file_with_error in files_with_error:
                    error_info = {"task_id": task_id,
                                "input_file_original_name": file_with_error,
                                "file_id": error_file_id,
                                "error_code": error_code,
                                "error_message": error_message,         # we log the Morpheus error message in the db, but the message in "status" API call response comes from models.constants.error_codes
                                "zip_file_error": zip_file_error,
                                "input_file_error": input_file_error
                                }
                    error_record = DbService.add_error_to_db(session, task_id, error_info)
                    error_records.append(error_record)

        return error_records


    @classmethod
    def get_aggregate_input_errors_for_task_id(self, session: Session, task_id: str):
        error_records = DbService.get_error_records_for_task_id(session, task_id)
        aggregated_input_errors = []
        errors_by_code = {}
        if error_records:
            for error_entry in error_records:
                error_message = getattr(ErrorCodesEnum, error_entry.error_code).value[1]
                error_code = error_entry.error_code_num
                input_file = error_entry.input_file_original_name
                if error_code in errors_by_code:
                    errors_by_code[error_code]["inputFiles"].append(input_file)
                else:
                    errors_by_code[error_code] = {"errorMessage": error_message, "inputFiles": [input_file]}
        for error_code in errors_by_code:
            aggregated_input_errors.append({"errorCode": error_code, "errorMessage": errors_by_code[error_code]["errorMessage"], "inputFiles": errors_by_code[error_code]["inputFiles"]})
        return aggregated_input_errors


    @classmethod
    def get_zip_file_errors_for_task_id(self, session: Session, task_id: str):
        error_records = DbService.get_error_records_for_task_id(session, task_id)
        aggregated_input_errors = []
        errors_by_code = {}
        if error_records:
            for error_entry in error_records:
                error_message = getattr(ErrorCodesEnum, error_entry.error_code).value[1]
                error_code = error_entry.error_code_num
                input_file = error_entry.input_file_original_name
                if error_code in errors_by_code:
                    errors_by_code[error_code]["inputFiles"].append(input_file)
                else:
                    errors_by_code[error_code] = {"errorMessage": error_message, "inputFiles": [input_file]}
        for error_code in errors_by_code:
            aggregated_input_errors.append({"errorCode": error_code, "errorMessage": errors_by_code[error_code]["errorMessage"], "inputFiles": errors_by_code[error_code]["inputFiles"]})
        return aggregated_input_errors


    @classmethod
    def create_error_report_for_file_id(self, session: Session, file_id: str):
        '''
        error_report_format:
        {
            "file_name": "somefile.ext",
            "errors": [
                {
                "errorCode": int,
                "errorMessage": "string"
                }
            ]
        }
        Other file info can then be added at the top level
        '''
        error_report_format = {}
        error_record_list = DbService.get_error_records_for_file_id(session, file_id)
        for error_record in error_record_list:
            error_message = getattr(ErrorCodesEnum, error_record.error_code).value[1]
            error_code = error_record.error_code_num
            if error_report_format.get(error_record.input_file_original_name):
                error_report_format[error_record.input_file_original_name].append({"errorCode": int(error_code),
                                                                                   "errorMessage": str(error_message)})
            else:
                error_report_format[error_record.input_file_original_name] = [{"errorCode": int(error_code),
                                                                               "errorMessage": str(error_message)}]
        return error_report_format
