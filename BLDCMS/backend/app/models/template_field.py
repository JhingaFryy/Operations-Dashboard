from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship

from app.database.base import Base
from app.models.minor_inspection import LocoModelList, canonical_loco_model


class TemplateField(Base):
    __tablename__ = "template_fields"
    # migrations/030: target for minor_inspection_checkpoint's composite foreign key.
    __table_args__ = (UniqueConstraint("id", "template_id", name="uq_template_field_id_template"),)

    id = Column(Integer, primary_key=True, index=True)

    template_id = Column(
        Integer,
        ForeignKey("checksheet_templates.id"),
        nullable=False
    )

    field_key = Column(String(100), nullable=False)

    # Widened to 1000 by migrations/028 (Minor Inspection checkpoints are printed text, never
    # truncated).
    field_label = Column(String(1000), nullable=False)

    field_type = Column(String(30), nullable=False)

    display_order = Column(Integer, nullable=False)

    required = Column(Boolean, default=True)

    unit = Column(String(30))

    default_value = Column(Text)

    options = Column(Text)

    # migrations/060: per-field locomotive-model scope. NULL (every existing field) means the field
    # applies to every locomotive the template itself applies to. A non-NULL list restricts it to
    # those canonical models - used by the 3_PHASE Bogie & Underframe performa, whose source
    # document carries a "WAP7 / WAG9 / WAG9H LOCOS" subsection that must never be shown to a WAP-5.
    # Deliberately the same concept, spelling and canonical form as minor_inspection_equipment
    # .loco_models (migration 053), not a second model-scope mechanism.
    loco_models = Column(LocoModelList)

    # migrations/064: the models this field is GENUINELY applicable to, for which "N/A" is not an
    # acceptable answer. NULL (every existing field) means no restriction. Deliberately a separate
    # column from loco_models above: that one decides whether the field is RENDERED AT ALL, this one
    # only decides whether N/A may be used to answer it. M7-HR 3_PHASE points 18-18.3 are printed for
    # every 3_PHASE locomotive but are real work only on a WAP-5.
    required_for_loco_models = Column(LocoModelList)

    NOT_APPLICABLE = "N/A"

    def na_is_allowed_for(self, loco_model: str | None) -> bool:
        """Whether "N/A" is an acceptable answer to this field for this locomotive.

        Unrestricted fields (the overwhelming majority) always allow it - "N/A" is simply a value
        like any other to them.

        A restricted field refuses it for the models it genuinely applies to, and ALSO for a
        locomotive whose model cannot be resolved: failing closed here means an unknown model is
        never let through the permissive path and must answer the row properly. The row itself is
        still visible and answerable - nothing is hidden.
        """
        if not self.required_for_loco_models:
            return True
        model = canonical_loco_model(loco_model)
        return model is not None and model not in self.required_for_loco_models

    def applies_to_loco_model(self, loco_model: str | None) -> bool:
        """Whether this field is in scope for a locomotive. Fail closed on an unknown model.

        Identical semantics to MinorInspectionEquipment.applies_to_loco_model: an unscoped field
        (loco_models NULL) applies to everything, and a scoped field needs a resolvable canonical
        model that is in its list - a locomotive whose model is missing or unrecognised gets the
        unscoped fields only, never the model-specific ones.
        """
        if self.loco_models is None:
            return True
        model = canonical_loco_model(loco_model)
        return model is not None and model in self.loco_models

    help_text = Column(Text)

    is_active = Column(Boolean, default=True)

    # Soft-delete/archival: set together when a DELETE is blocked by real historical
    # checksheet_value references (FK: checksheet_value.field_id) instead of raising a
    # ForeignKeyViolation - see template_field_service.delete_field. Distinct from is_active,
    # which an admin may also toggle manually without the field ever having been "deleted".
    is_deleted = Column(Boolean, nullable=False, default=False)
    deleted_at = Column(DateTime, nullable=True)

    # migrations/090: this field replaced an archived predecessor whose answer format or meaning
    # changed after it already had saved answers (see app/services/template_field_revision.py). The
    # predecessor keeps those answers and its original definition; this row carries the same
    # field_key so cross-template pairing (TB/TA) is unaffected.
    revision_of_field_id = Column(Integer, ForeignKey("template_fields.id"), nullable=True)
    # Options withdrawn from future input, same comma-separated form as `options`. A stored answer
    # naming one of them is still read exactly as stored.
    retired_options = Column(Text, nullable=True)

    # --- Module 29.5: Dynamic Checksheet Template Engine ---
    # All generic/reusable - never named after any specific equipment (e.g. TMB), so the same
    # columns serve every future equipment's template.

    # Numeric range validation (field_type == 'numeric_range'). Unit reuses the existing `unit`
    # column above rather than duplicating it.
    min_value = Column(Float, nullable=True)
    max_value = Column(Float, nullable=True)
    decimal_precision = Column(Integer, nullable=True)
    # migrations/090: whether a value equal to min_value / max_value passes. Both default TRUE,
    # which is how every bound has always been evaluated.
    min_inclusive = Column(Boolean, nullable=False, default=True, server_default="1")
    max_inclusive = Column(Boolean, nullable=False, default=True, server_default="1")
    # Shown with a FAIL result instead of the generic out-of-range text, when set.
    validation_message = Column(String(300), nullable=True)

    # Read-only reference columns shown alongside the editable observation in a checklist-style
    # row ("Sr No" and "Checking Point Details" are already covered by the existing
    # display_order/field_label columns - only "Standard" and "Authority" are genuinely new).
    standard_value = Column(Text, nullable=True)
    authority_reference = Column(String(255), nullable=True)

    # Self-referential grouping (field_type == 'group') - supports arbitrary nesting depth, so
    # "Run Test After Assembly" -> "No Load Current" -> "U"/"V"/"W" is just three levels of the
    # same parent_field_id chain, with every label/unit/range still coming from this same table.
    parent_field_id = Column(Integer, ForeignKey("template_fields.id"), nullable=True)

    # Multi-page templates. Defaults to 1 so every pre-existing field (created before this
    # module) is implicitly "page 1" with no data migration required.
    page_number = Column(Integer, nullable=False, default=1, server_default="1")

    # --- Module 29.9: Automatic Checksheet Validation Engine ---
    # See app/services/validation_service.py for how these are consumed. Rules 1/2 (minimum/range)
    # need no column of their own - they're already fully expressed by min_value/max_value above.

    # Opt-in identifier for a cross-field rule that can't be inferred from a single field's own
    # metadata alone - currently only 'percentage_difference' (Rules 3/4), set on a GROUP field.
    validation_rule = Column(String(50), nullable=True)

    # Generic percentage parameter for validation_rule='percentage_difference' (10% for winding
    # resistance/inductance comparison, 5% for phase/lug temperature imbalance) - reusable for any
    # future percentage-based rule, not specific to this one.
    validation_threshold = Column(Float, nullable=True)

    # Comma-separated list of this field's own option/boolean values that constitute a FAIL
    # (Rules 5/6), e.g. "Not in Green Zone", "Crack Found", "Abnormal", "false" - always read from
    # here, never hardcoded in the validation engine or the PDF generator.
    negative_values = Column(Text, nullable=True)

    template = relationship(
        "ChecksheetTemplate",
        back_populates="fields"
    )

    parent = relationship("TemplateField", remote_side=[id], foreign_keys=[parent_field_id], backref="children")

    @property
    def is_source_controlled(self) -> bool:
        """True when the template that owns this field is generated by the Minor seed pipeline."""
        template = self.template
        return template is not None and template.minor_inspection_equipment_id is not None


    def breadcrumb_label(self) -> str:
        """Flattens a possibly-nested (GROUP) field into one readable label - e.g. a "DE" leaf
        under "Bearing Seat Dia. of Rotor Shaft (for 6313)" becomes "Bearing Seat Dia. of Rotor
        Shaft (for 6313) > DE", since a bare "DE"/"U"/"V" alone is ambiguous once several groups
        reuse the same leaf labels. Shared by pdf_service and checksheet_service so every consumer
        (PDF, Dashboard, Android) shows the same qualified label without duplicating this logic."""
        parts = [self.field_label]
        parent = self.parent
        while parent is not None:
            parts.append(parent.field_label)
            parent = parent.parent
        return " > ".join(reversed(parts))

    def effective_standard_value(self) -> str | None:
        """A grouped leaf (e.g. "Winding Resistance for Comparison > RY") usually has no
        standard_value of its own - the original paper checksheet lists Standard/Authority once
        per checking point (the group, e.g. "Difference not more than 10%"), not once per
        sub-observation. Walks up the parent chain and returns the nearest ancestor's value,
        falling back to this field's own value first. Shared by pdf_service and checksheet_service
        so every consumer (PDF, Dashboard, Android) resolves the same inherited value."""
        field = self
        while field is not None:
            if field.standard_value:
                return field.standard_value
            field = field.parent
        return None

    def effective_authority_reference(self) -> str | None:
        """Same inheritance as effective_standard_value(), for authority_reference - the two are
        resolved independently since a group may set one but not the other (e.g. a sub-group only
        adds its own standard_value while the authority still comes from a higher ancestor)."""
        field = self
        while field is not None:
            if field.authority_reference:
                return field.authority_reference
            field = field.parent
        return None
