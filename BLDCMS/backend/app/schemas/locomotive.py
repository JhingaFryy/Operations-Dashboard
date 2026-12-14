from typing import Optional

from pydantic import BaseModel, Field


class LocomotiveCreate(BaseModel):
	loco_number: str = Field(max_length=10)
	loco_model: str = Field(max_length=20)
	#: Optional; when sent it must be the technology BL-DCMS's map gives the model.
	technology: Optional[str] = None


class LocomotiveUpdate(BaseModel):
	loco_number: str = Field(max_length=10)
	loco_model: str = Field(max_length=20)
	technology: str | None = None
	#: None = unchanged. Changing it is Admin-only (use the deactivate/reactivate routes).
	is_active: Optional[bool] = None


class LocomotiveResponse(BaseModel):
	id: int
	loco_number: str
	loco_model: str
	technology: str
	is_active: bool

	class Config:
		from_attributes = True


class LocomotiveModelOption(BaseModel):
	loco_model: str
	technology: str
