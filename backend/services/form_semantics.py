"""Section-aware semantics for the editable Optima and SBI claim templates.

An unrecognised section stays manual. In particular a witness, bank employee,
related person or attachment checklist must never inherit applicant identity.
"""
from __future__ import annotations

import re

CORRESPONDENCE_SAME_AS = "kyc_correspondence_same_as"
CORRESPONDENCE_PREFIX = "kyc_application_form_correspondence_local_address_"
KYC_AADHAAR_NUMBER = "kyc_aadhaar_number"
KYC_AADHAAR_PROOF = "kyc_aadhaar_proof"


def claim_semantic(name: str) -> tuple[bool, str | None]:
    key = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    groups = {
        "part_a_details_of_primary_insured_": {
            "policy_no": "health_policy_number", "name": "health_policyholder_full_name",
            "address_line_1": "health_policyholder_address", "phone_no": "health_policyholder_phone_number",
            "email_id": "health_policyholder_email",
        },
        "part_a_details_of_insured_person_hospitalised_": {
            "name": "patient_full_name", "date_of_birth": "patient_date_of_birth",
            "age": "patient_age_years", "gender": "patient_gender", "relationship": "patient_relationship",
            "address_line_1": "patient_address", "telephone_no": "contact_details",
            "mobile_no": "contact_details", "e_mail_id_if_any": "patient_email", "occupation": "patient_occupation",
        },
        "part_a_details_of_hospitalisation_": {
            "name_of_the_hospital_where_admitted": "provider_name", "date_of_admission": "admission_date",
            "date_of_injury_date_of_disease_first_detected_date_of_delivery": "symptom_onset_date",
            "date_of_discharge": "discharge_date", "time_of_admission": "admission_time",
            "time_of_discharge": "discharge_time", "room_category_occupied": "room_category",
            "hospitalisation_due_to": "hospitalization_reason", "if_medico_legal": "medico_legal",
            "reported_to_police": "reported_to_police", "system_of_medicine": "system_of_medicine",
        },
        "part_a_details_of_claim_": {
            "hospitalisation_expenses": "hospitalisation_expenses", "ambulance_charges": "ambulance_reimbursement",
            "pre_hospitalisation_expenses": "pre_hospitalisation_expenses", "post_hospitalisation_expenses": "post_hospitalisation_expenses",
            "organ_donor_expenses": "organ_donor_expenses", "air_ambulance_cover": "air_ambulance_expenses",
            "alternative_treatments": "alternative_treatment_expenses", "non_medical_expenses": "non_medical_expenses",
        },
        "part_a_details_of_primary_insured_s_bank_account_": {
            "pan": "payee_pan_number", "account_number": "bank_account_number", "bank_name_branch": "bank_name_branch",
            "ifsc_code": "bank_ifsc", "micr_no": "bank_micr",
        },
        "part_b_details_of_hospital_": {
            "name_of_the_hospital_where_treated": "provider_name", "hospital_id": "provider_id",
            "name_of_the_treating_doctor": "admitting_doctor_details", "phone_no": "provider_phone_number",
            "type_of_hospital": "hospital_network_status", "qualification": "doctor_qualification",
            "registration_no_with_state_code": "doctor_registration",
        },
        "part_b_details_of_patient_admitted_": {
            "name_of_the_patient": "patient_full_name", "ip_registration_number": "ip_number",
            "gender": "patient_gender", "date_of_birth": "patient_date_of_birth", "age": "patient_age_years",
            "date_of_admission": "admission_date", "time_of_admission": "admission_time",
            "date_of_discharge": "discharge_date", "time_of_discharge": "discharge_time",
            "type_of_admission": "admission_type", "total_claimed_amount": "medical_claimed_amount",
            "status_at_time_of_discharge": "discharge_status",
        },
        "part_b_details_of_ailments_diagnosed_primary_": {
            "icd_10_codes_primary_diagnosis": "primary_diagnosis_code",
            "icd_10_codes_additional_diagnosis": "additional_diagnosis_code",
            "icd_10_codes_co_morbidities": "diagnosis_comorbidities",
            "details_of_procedure_s_done": "procedure_description",
            "icd_10_pcs_procedure_1": "procedure_code",
            "pre_authorization_obtained": "preauthorization_obtained",
            "if_authorization_by_network_hospital_not_obtained_give_reason": "preauthorization_reason",
            "hospitalisation_due_to_injury": "hospitalization_due_to_injury", "medico_legal": "medico_legal",
        },
        "part_b_details_in_case_of_non_network_hospital_": {
            "address_of_the_hospital_line_1": "provider_address", "address_of_the_hospital": "provider_address",
            "phone_no": "provider_phone_number", "registration_no_with_state_code": "hospital_registration",
            "hospital_pan": "hospital_pan", "no_of_in_patient_beds": "hospital_beds",
            "facilities_available_in_hospital_ot": "hospital_has_ot", "facilities_available_in_hospital_icu": "hospital_has_icu",
            "facilities_available_in_hospital_others": "hospital_other_facilities",
        },
        "part_b_declaration_by_hospital_": {
            "date": "hospital_declaration_date", "place": "hospital_declaration_place",
        },
        "policy_holder_claimant_details_": {
            "policy_no": "motor_policy_number", "period_of_insurance_from": "motor_policy_start_date",
            "period_of_insurance_to": "motor_policy_end_date", "name_as_per_policy": "motor_insured_full_name",
            "address": "motor_insured_address", "pin_code": "motor_pincode", "state": "motor_state",
            "e_mail": "motor_email", "phone_no": "motor_phone_number", "mobile_no": "motor_phone_number",
        },
        "vehicle_details_": {
            "registration_no": "vehicle_number", "engine_no": "engine_number", "chassis_no": "chassis_number",
            "make": "vehicle_make", "model": "vehicle_model", "date_of_registration": "vehicle_registration_date",
            "class_of_vehicle": "vehicle_class",
        },
        "loss_details_": {
            "date_of_occurrence": "accident_date", "time_of_occurrence": "accident_time",
            "place_of_occurrence": "accident_place", "short_description_of_loss": "accident_description",
            "no_of_people_travelling_in_the_insured_vehicle_at_the_time_of_loss": "number_of_occupants",
            "a_m_p_m": "accident_time_am_pm", "accident_theft": "loss_type",
            "is_loss_reported_to_police": "reported_to_police", "police_station": "police_station", "diary_fir_no": "fir_number",
        },
        "details_of_driver_at_the_material_time_of_accident_": {
            "name_of_driver": "driver_full_name", "contact_no": "driver_phone_number",
            "relationship_with_insured": "driver_relationship", "driving_license_no": "driving_license_number",
            "issuing_rto": "license_issuing_authority", "class_of_vehicle_authorized_to_drive": "authorized_vehicle_type",
            "issue_date": "license_issue_date", "expiry_date": "license_expiry_date", "license_type": "license_type",
        },
        "direct_fund_transfer_eft_mandate_form_": {
            "bank_name": "bank_name", "branch": "bank_branch", "city": "bank_city", "state": "bank_state",
            "ifsc_code": "bank_ifsc", "micr_code": "bank_micr", "payee_account_no": "bank_account_number",
            "name_of_payee": "bank_payee_name",
        },
    }
    # More specific prefixes take precedence (bank-account versus insured).
    for prefix in sorted(groups, key=len, reverse=True):
        if key.startswith(prefix):
            return True, groups[prefix].get(key[len(prefix):])
    if key.startswith("part_a_details_of_bills_enclosed_row_"):
        match = re.fullmatch(r"part_a_details_of_bills_enclosed_row_(\d+)_(.+)", key)
        columns = {"s_no": "serial", "bill_no": "number", "date": "date", "issued_by": "issuer", "towards": "purpose", "amount_rs": "amount"}
        if match and match[2] in columns:
            return True, f"bill_{match[1]}_{columns[match[2]]}"
        return True, None
    if key.startswith("kyc_application_form_"):
        tail = key.removeprefix("kyc_application_form_")
        if tail.startswith("personal_details_name_"):
            return True, "kyc_" + tail.removeprefix("personal_details_name_").replace("middle_names", "middle_name")
        exact = {
            "personal_details_gender": "kyc_gender", "personal_details_date_of_birth": "kyc_date_of_birth",
            "proof_of_identity_poi_pan_card": "kyc_pan_number",
            "proof_of_identity_poi_uid_aadhaar": KYC_AADHAAR_NUMBER,
            "proof_of_identity_poi_e_uid_aadhaar": KYC_AADHAAR_PROOF,
            "proof_of_identity_poi_driving_licence": "kyc_driving_license_number",
            "proof_of_identity_poi_passport_number": "kyc_passport_number", "proof_of_identity_poi_voter_id_card": "kyc_voter_id_number",
            "current_permanent_overseas_address_line_1": "kyc_address",
            "current_permanent_overseas_address_city_town_village": "kyc_city",
            "current_permanent_overseas_address_pin_post_code": "kyc_pincode",
            "current_permanent_overseas_address_state_u_t_code": "kyc_state_code",
            "correspondence_local_address_details_same_as_current_permanent_overseas_address_details": CORRESPONDENCE_SAME_AS,
            "correspondence_local_address_line_1": "kyc_address",
            "correspondence_local_address_city_town_village": "kyc_city",
            "correspondence_local_address_pin_post_code": "kyc_pincode",
            "correspondence_local_address_state_u_t_code": "kyc_state_code",
            "contact_details_mobile_number": "kyc_phone_number", "contact_details_email_id": "kyc_email",
            "applicant_declaration_date": "kyc_declaration_date",
        }
        return True, exact.get(tail)
    if key.startswith(("part_a_", "part_b_", "annexure_", "witness_details_", "occupants_passenger_", "list_of_indicative_documents_", "third_party_")):
        return True, None
    if key.startswith(("satisfaction_note_", "discharge_voucher_")):
        # Settlement/payment assertions require their own explicit evidence.
        for tail, semantic in (("policy_number", "motor_policy_number"), ("policy_no", "motor_policy_number"),
                               ("vehicle_number", "vehicle_number"), ("vehicle_registration_no", "vehicle_number"),
                               ("name_of_insured_claimant", "motor_insured_full_name"), ("date_of_accident_theft", "accident_date")):
            if key.endswith("_" + tail):
                return True, semantic
        return True, None
    return False, None


def claim_section(name: str) -> str | None:
    pieces = name.split(" - ")
    if name.startswith(("Part A -", "Part B -", "KYC Application Form -", "Annexure A1 -")):
        return " / ".join(pieces[:2])
    if len(pieces) > 1 and name.startswith(("Policy Holder", "Vehicle Details", "Loss Details", "Details of Driver", "Direct Fund", "Witness", "Occupants", "Satisfaction", "Discharge Voucher", "List of Indicative")):
        return pieces[0]
    return None
