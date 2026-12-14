from typing import Optional
from pydantic import BaseModel


class EquipmentCreate(BaseModel):
	equipment_code: str
	equipment_name: str
	description: Optional[str] = None


class EquipmentUpdate(BaseModel):
	# Partial update: an omitted attribute is left as it is. (is_active used to default to True, so
	# any edit that did not repeat it silently reactivated a deactivated equipment.)
	equipment_code: Optional[str] = None
	equipment_name: Optional[str] = None
	description: Optional[str] = None
	is_active: Optional[bool] = None


class EquipmentResponse(BaseModel):
	id: int
	equipment_code: str
	equipment_name: str
	is_active: bool
	used_in: Optional[str] = None
	description: Optional[str] = None

	class Config:
		from_attributes = True


class EquipmentClone(BaseModel):
	equipment_code: str
	equipment_name: str
	copy_mappings: bool = True


class EquipmentRestore(BaseModel):
	# Section mappings to switch back on (the ids a deactivation reported); none by default.
	reactivate_mapping_ids: list[int] = []
