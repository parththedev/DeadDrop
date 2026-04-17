from pydantic import BaseModel, Field


class MessageBase(BaseModel):
    message: str = Field(min_length=1, max_length=500)   
    ttl_seconds: int = Field(default=86400, ge=300, le=604800) # min 5mins max 7 days, default 24hrs

class MessageResponse(BaseModel):
    message:str
    ttl_seconds:int
    
