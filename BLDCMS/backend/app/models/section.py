from sqlalchemy import Column, DateTime, Integer, String
from sqlalchemy.sql import func

from app.database.base import Base


class Section(Base):
	"""An organizational section.

	`code` IS MAPPED HERE AS OF THIS CHANGE, and that is a repair, not a feature. The production
	table has carried `code varchar(50) NOT NULL UNIQUE` for some time - Operations Dashboard owns
	it and identifies every section by it (M1-HR, M2-HR, SHIFT, ...) - but this model never
	declared it. So every INSERT this application generated omitted a NOT NULL column, and
	POST /sections failed for ANY new section with:

	    IntegrityError: null value in column "code" of relation "sections"
	    violates not-null constraint

	which is why PPIO could not be created. No DDL is involved in fixing it: the column already
	exists, with exactly these constraints. Existing rows are untouched.

	A section is NOT automatically a maintenance section. Which sections perform Minor Inspection
	is decided by app/domain/minor_inspection_sections.REQUIRED_MINOR_SECTIONS - an explicit
	allow-list in code - and whether a section performs checksheet work at all is decided by
	app/domain/section_capability. Adding a row here grants nothing.
	"""

	__tablename__ = "sections"

	id = Column(Integer, primary_key=True, index=True)
	name = Column(String(100), unique=True, nullable=False)
	# Operations Dashboard's canonical identity for a section, and the value every cross-system
	# rule is keyed on (LOCO_MOVEMENT_SECTION_CODES, equipment-section mapping, booking routing).
	#
	# THE DEFAULT IS A BACKSTOP FOR INTERNAL CONSTRUCTION, NOT A LICENCE TO GUESS.
	# This column is NOT NULL in the database but was unmapped here for a long time, so 58 places
	# across this repository build Section(name=...) with no code - test fixtures, seeds and
	# scripts. Mapping the column without a default turns every one of those into an
	# IntegrityError, which is churn with no behavioural meaning.
	#
	# Mirroring `name` is the factually correct value for this shed rather than an invention: all
	# fifteen live sections have code == name (M1-HR/M1-HR, SHIFT/SHIFT, ...). It is also only a
	# fallback - the API path does NOT rely on it. SectionCreate.code is REQUIRED, because the
	# code is the identity another application matches its authorization against and this
	# application must not choose it on a caller's behalf.
	code = Column(
		String(50),
		unique=True,
		nullable=False,
		default=lambda ctx: (ctx.get_current_parameters() or {}).get("name"),
	)
	created_at = Column(DateTime, server_default=func.now())
