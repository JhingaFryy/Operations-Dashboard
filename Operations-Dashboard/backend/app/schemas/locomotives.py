from pydantic import BaseModel


class LocomotiveOut(BaseModel):
    loco_number: str
    #: BL-DCMS's loco_model (e.g. 'WAG9HC', 'WAP-7') - the field name is kept for compatibility.
    loco_type: str
    #: '3_PHASE' / 'CONVENTIONAL' from the rdcms master. Additive; older clients ignore it.
    technology: str | None = None


class LocomotiveModelOption(BaseModel):
    loco_model: str
    technology: str
