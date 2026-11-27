# AleDoc Department Clinical Modules — Backend Integration

## Scope

This implementation adds a shared, tenant-scoped record and lifecycle API for nine hospital modules:

- `doctors`
- `nursing`
- `laboratory`
- `pharmacy`
- `radiology`
- `blood_bank`
- `physiotherapy`
- `theatre`
- `emergency`

Medical Records remains available through the existing `medical_records.py` router. The implementation also adds domain-specific department assignment roles where useful.

The module identifiers above are API module identifiers. Hospitals continue to create their own department names and assign staff to those departments; the software does not require a department to be named "Laboratory", "Radiology", etc.

## Important implementation boundary

The new modules use a shared `ClinicalModuleRecord` envelope with module-specific `record_type` values and required-field validation. It provides tenant ownership, department ownership, patient/encounter linkage, optional service-request linkage, status transitions, verification, event history, notifications, and audit records.

It is a backend prototype foundation, not a complete clinical product or a production-ready electronic medical record. The `details` field is JSON and currently receives required-key and JSON-size validation. Before clinical deployment, each record type must be migrated to dedicated typed tables/field schemas and receive workflow-specific validation. In particular, this release does not calculate stock balances, medication doses, blood compatibility, theatre conflicts, clinical scores, or treatment recommendations. It does not connect to laboratory analysers, PACS, pharmacy dispensing devices, or blood-bank equipment.

No clinical decision is automated. Clinical content is entered and reviewed by authorized professionals.

## Department assignment roles

The following additional roles can now be assigned to departments:

- `laboratory_technician`
- `radiologist`
- `blood_bank_technician`
- `physiotherapist`
- `surgeon`
- `emergency_clinician`

Existing roles remain available: `department_lead`, `clinician`, `nurse`, `technician`, `pharmacist`, `administrative_staff`, and `medical_records_officer`.

Module authorization is based on an active hospital membership, an active department, an active assignment to that department, and a role allowed for the module. Patient-linked records additionally require a valid active patient-hospital link and encounter. Without a service request, the encounter must belong to the same department and the user must be an active encounter care-team member. Cross-department records must be linked to an active, authorized interdepartmental service request.

Hospital administrators do not automatically receive access to clinical module records. Administrative staff do not receive clinical access merely because they can register encounters.

## API

Base path:

`/api/hospitals/{hospital_id}/clinical-modules/{module_code}`

All endpoints require a bearer access token.

### Create a record

`POST /records`

```json
{
  "department_id": 12,
  "record_type": "assessment",
  "patient_hospital_link_id": 34,
  "encounter_id": 56,
  "title": "Initial clinical assessment",
  "priority": "normal",
  "details": {
    "assessment": "Clinician-entered assessment",
    "subjective": "Patient-reported symptoms",
    "objective": "Examination findings"
  }
}
```

### List records

`GET /records?department_id=12&status=draft&limit=30&offset=0`

The list is restricted to the requested hospital, module, department, active staff assignment, role, and record-level access checks.

### Retrieve one record

`GET /records/{record_id}`

### Update a draft

`PATCH /records/{record_id}`

Only the creator or an authorized department lead can update a draft. Submitted or later records cannot be silently edited.

### Transition a record

`POST /records/{record_id}/transitions`

Supported actions:

- `submit`: creator moves a draft to submitted.
- `process`: authorized destination staff moves a submitted record to in-progress.
- `verify`: a department lead other than the creator verifies an in-progress record.
- `complete`: a verified record is completed.
- `reject`: department lead rejects a submitted or in-progress record.
- `cancel`: creator or department lead cancels a draft or submitted record.

The API appends a `ClinicalModuleEvent` for each transition. There is no delete endpoint.

### View event history

`GET /records/{record_id}/events`

Event history is append-only through the API.

## Record types and required fields

All values below are placed inside the `details` object.

| Module | Record types | Required fields |
|---|---|---|
| Doctors | `assessment` | `assessment` |
| Doctors | `diagnosis` | `diagnosis` |
| Doctors | `treatment_plan` | `plan` |
| Doctors | `prescription` | `medication`, `dose` |
| Doctors | `laboratory_order` | `test_name` |
| Doctors | `imaging_order` | `modality`, `body_site` |
| Doctors | `clinical_review` | `review` |
| Nursing | `assessment` | `assessment` |
| Nursing | `care_plan` | `plan` |
| Nursing | `observation` | `observation_type`, `value` |
| Nursing | `medication_administration` | `medication`, `dose`, `administered_at` |
| Nursing | `intake_output` | `kind`, `amount`, `unit` |
| Nursing | `handover` | `handover` |
| Laboratory | `test_catalogue` | `test_code`, `test_name` |
| Laboratory | `test_order` | `test_code` |
| Laboratory | `specimen` | `specimen_type`, `collected_at` |
| Laboratory | `result` | `test_name`, `result` |
| Laboratory | `verification` | `result_record_id`, `decision` |
| Laboratory | `critical_result` | `result_record_id`, `notification_note` |
| Pharmacy | `medication_catalogue` | `medication_name`, `strength`, `form` |
| Pharmacy | `prescription_review` | `prescription_record_id`, `decision` |
| Pharmacy | `dispense` | `prescription_record_id`, `medication`, `quantity` |
| Pharmacy | `refill` | `dispense_record_id`, `quantity` |
| Pharmacy | `stock_movement` | `medication`, `quantity`, `movement_type` |
| Pharmacy | `batch` | `medication`, `batch_number`, `expiry_date`, `quantity` |
| Radiology | `imaging_order` | `modality`, `body_site` |
| Radiology | `schedule` | `scheduled_at` |
| Radiology | `examination` | `performed_at` |
| Radiology | `report` | `findings`, `impression` |
| Radiology | `verification` | `report_record_id`, `decision` |
| Blood Bank | `blood_component` | `component_type`, `blood_group` |
| Blood Bank | `donor` | `donor_reference`, `eligibility_review` |
| Blood Bank | `donation` | `donor_reference`, `donated_at`, `volume_ml` |
| Blood Bank | `inventory` | `component_type`, `blood_group`, `units`, `expiry_date` |
| Blood Bank | `compatibility_test` | `patient_blood_group`, `donor_blood_group`, `test_result` |
| Blood Bank | `issue` | `component_id`, `patient_link_id`, `issued_at` |
| Blood Bank | `return` | `issue_record_id`, `return_reason` |
| Blood Bank | `transfusion` | `issue_record_id`, `started_at` |
| Blood Bank | `reaction` | `transfusion_record_id`, `reaction_description` |
| Physiotherapy | `functional_assessment` | `assessment` |
| Physiotherapy | `rehabilitation_plan` | `goals`, `plan` |
| Physiotherapy | `treatment_session` | `session_at`, `interventions` |
| Physiotherapy | `progress` | `progress_note` |
| Physiotherapy | `discharge` | `outcome`, `follow_up_required` |
| Physiotherapy | `follow_up` | `follow_up_at`, `note` |
| Theatre | `theatre_schedule` | `scheduled_at`, `procedure` |
| Theatre | `surgical_case` | `procedure`, `surgeon_user_id` |
| Theatre | `preoperative_checklist` | `checklist` |
| Theatre | `operative_record` | `procedure`, `operative_findings` |
| Theatre | `postoperative_note` | `postoperative_note` |
| Theatre | `consumable` | `item`, `quantity` |
| Emergency | `arrival` | `arrived_at`, `arrival_mode` |
| Emergency | `triage` | `triage_level`, `assessment` |
| Emergency | `observation` | `observation_type`, `value` |
| Emergency | `intervention` | `intervention`, `performed_at` |
| Emergency | `disposition` | `disposition`, `decision_at` |

The current `optional_patient` record categories are catalogues, stock/inventory, donor/donation, and theatre consumables as defined in `app/routers/clinical_modules.py`. Other record types require both an active patient link and encounter. Verification must be performed by a different authorized user; the permitted verifier roles are configured by module in `VERIFY_ROLES`.

## Notifications and audit

- Interdepartmental response notifications are sent only to the active request creator in the same hospital.
- Critical laboratory result notifications are sent to active clinician/department-lead members of the linked encounter care team.
- Notification messages do not include patient names, identifiers, or result values.
- Successful create, list, view, update, transition, and event-history operations write audit entries without storing clinical payloads or search text.

## Migration and rollback

New migration:

`b81e2f4c9a71_add_department_clinical_modules.py`

It adds `clinical_module_records` and `clinical_module_events`. It is forward-only by design. Do not downgrade it or delete clinical data. Use a reviewed forward migration for any future schema correction.

## Deployment status

Development prototype only. Do not use this release for live patient care. Before a hospital pilot, complete clinical governance, privacy and regulatory review, threat modelling, encryption/key management, dedicated typed clinical schemas, authorization testing, backup/restore drills, monitoring, incident response, and clinical workflow validation.
