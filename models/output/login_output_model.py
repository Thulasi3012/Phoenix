from datetime import datetime
from typing import Optional

class LoginOutputModel:
    def __init__(self,token: str, valid_until:datetime) -> None:
        self.token = token
        self.valid_until = valid_until