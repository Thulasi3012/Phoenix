from typing import Optional
from pydantic import BaseModel

class LoginInputModel(BaseModel):
    username: Optional[str]
    password: Optional[str]
    access_key: Optional[str]