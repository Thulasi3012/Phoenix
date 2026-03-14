from typing import Dict, Generic, List, Optional, TypeVar
from pydantic.generics import GenericModel
from log.logger import getAppLogger

log = getAppLogger()

T = TypeVar('T')

class ReturnModel(GenericModel, Generic[T]):
    data: Optional[T]
    is_success: bool
    internal_message: Optional[str]
    external_message: Optional[str]
    error_codes: Optional[T]
    
    class Config:
        arbitrary_types_allowed = True

    @classmethod
    def error(self, external_message : str, internal_message : str = '', error_codes: T = None, create_log : bool = True):
        internal_message = external_message or internal_message
        d = {'is_success': False, "error_codes": error_codes, 'external_message': external_message, "internal_message": internal_message}
        if create_log:
            log.error(f"error_codes = {error_codes}")
            log.error(f'internal_message = {internal_message}')
            log.error(f"external_message = {external_message}")
        r = ReturnModel[T](**d)
        return r

    @classmethod
    def success(self, data : T):
        d = {'is_success' : True, 'data': data}
        r = ReturnModel[T](**d)
        return r

class StatusModel(GenericModel, Generic[T]):
    data: Optional[T]
    task_data: Optional[T]
    is_success: bool
    internal_message: Optional[str]
    external_message: Optional[str]
    error_codes: Optional[T]
    
    class Config:
        arbitrary_types_allowed = True

    @classmethod
    def error(self, external_message: str, internal_message: str = '', error_codes: T = None, create_log: bool = True):
        internal_message = external_message or internal_message
        d = {'is_success': False, "error_codes": error_codes, 'external_message': external_message, "internal_message": internal_message}
        if create_log:
            log.error(f'internal_message = {internal_message}')
            log.error(f"external_message = {external_message}")
            r = StatusModel[T](**d)
        return r

    @classmethod
    def success(self, task_data : T, file_statuses : T, external_message : str, error_codes: T = None ):
        d = {'is_success' : True, 'data': file_statuses, "task_data": task_data, "error_codes": error_codes, "external_message": external_message }
        r = StatusModel[T](**d)
        return r

class StatusModelTRX(GenericModel, Generic[T]):
    task_id: Optional[T]
    task_creation_time:  Optional[T]
    task_completion_time:  Optional[T]
    task_ready_for_download: bool
    current_status_code: Optional[int]
    current_status: Optional[str]
    errors_aggregated: Optional[T]
    data: Optional[T]
    internal_message: Optional[str]
    external_message: Optional[str]
    is_success: bool
    
    class Config:
        arbitrary_types_allowed = True


    @classmethod
    def success(self, task_data : T, file_statuses : T, errors_data : T, external_message : str):

        d = {'data': file_statuses, 
            "task_id" : task_data["task_id"], 
            "task_creation_time": task_data["task_creation_time"], 
            "task_completion_time": task_data["task_completion_time"],
            "task_ready_for_download": task_data["task_ready_for_download"],
            "current_status_code": 12,
            "current_status": "Complete",
            "errors_aggregated": errors_data,
            "external_message" : external_message,
            "is_success" : True}
        r = StatusModelTRX[T](**d)
        return r