"""Initial values for page 7 of the Optima Secure KYC form."""

_SECTIONS = {
    "Correspondence / Local Address": {
        "Line 1": "Flat 8, Palm Court",
        "Line 2": "12 Willow Lane",
        "Line 3": "Andheri West",
        "City / Town / Village": "Mumbai",
        "District": "Mumbai",
        "Pin / Post Code": "400053",
        "State / U T Code": "MH",
        "ISO 3166 Country Code": "IN",
    },
    "Contact Details": {
        "Tel (Off) - STD Code": "022",
        "Tel (Off) - Number": "00000000",
        "Tel (Res) - STD Code": "022",
        "Tel (Res) - Number": "00000000",
        "Mobile - Country Code": "91",
        "Mobile - Number": "0000000000",
        "FAX - STD Code": "022",
        "FAX - Number": "00000000",
        "Email ID": "contact@example.invalid",
    },
    "Details of Related Person": {
        "Name - Prefix": "Mr",
        "Name - First Name": "Aarav",
        "Name - Middle Names": "Kiran",
        "Name - Last Name": "Shah",
        "KYC Number of Related Person (if available)": "NA",
        "Addition / Deletion": "Addition of Related Person",
        "Related Person Type": "Authorized Representative",
    },
    "Proof of Identity of Related Person": dict.fromkeys((
        "Passport Number", "Passport Expiry Date", "Voter ID Card", "PAN Card", "Driving Licence",
        "Driving Licence Expiry Date", "UID (Aadhaar)", "NREGA Job Card",
        "Others - Document notified by the central government", "Others - Identification Number",
        "Simplified Measures Account - Document Type code", "Simplified Measures Account - Identification Number",
    ), "NA"),
    "Applicant Declaration": {"Date": "27/11/2026", "Place": "Mumbai"},
    "Attestation / For Office Use Only": dict.fromkeys((
        "KYC Verification carried out by - Date", "KYC Verification carried out by - Emp Name",
        "KYC Verification carried out by - Emp Code", "KYC Verification carried out by - Emp Designation",
        "KYC Verification carried out by - Emp Branch", "Institution Details - Name", "Institution Details - Code",
    ), "Pending"),
}

PAGE_7_DEFAULTS = {
    f"KYC Application Form - {section} - {field}": value
    for section, fields in _SECTIONS.items()
    for field, value in fields.items()
}
