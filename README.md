# DocuVoice

DocuVoice is an offline-first React and FastAPI application that extracts identity data, maps it into an uploaded AcroForm insurance PDF, supports deterministic validation and voice corrections, and exports a filled copy of the original form.

The default workflow does not need Gemini, a CDN, a hosted database, embeddings, RAG, or a local LLM. Optional online services live behind replaceable interfaces and cannot erase the backend-owned form state when unavailable.

## Current offline workflow

1. Upload a digital PDF or an image/scanned PDF.
2. Extract selectable PDF text directly and run PaddleOCR only on embedded raster images or uploaded images. Mixed PDFs combine both sources; whole PDF pages are never rendered for OCR.
3. Classify Aadhaar, PAN, voter ID, driving licences, and insurance-policy text with local rules while preserving raw text, normalized values, source documents, bounding boxes, and OCR scores. Match labels to nearby values within each OCR image region, so shuffled multi-column text does not mix labels from different images. Extract motor-policy identifiers, licence details, labelled accident notes, and card addresses. Unsupported or ambiguous layouts can leave values missing for manual review.
4. Upload a fillable AcroForm PDF. Its field names, tooltips, types, choices, and required flags are inspected locally with pypdf.
5. Map only non-conflicting identity values into semantically matching form fields.
6. Review required fields, PAN format, Aadhaar Verhoeff checksum, dates, and cross-document name/value consistency.
7. Type directly into the form fields or use optional Gemini Live voice for conversational corrections through backend-owned form tools.
8. Preview/download the completed original PDF inside the app. Export errors appear inline beside the preview button.

The interface has two pages: documents first, then form upload and the scrollable
review fields. Documents advance to page two after processing; the back button
keeps the current session. The voice button stays fixed at the right edge.

The **Use fabricated demo identity** action exercises the full mapping, validation, correction, and PDF pipeline without a real document or OCR model.

For motor claims, insured names come from policy labels and driver names from
driving licences or explicit driver labels. Different extracted addresses remain
source choices. Supported licence details include DL number, Valid Till/expiry,
issuing authority, DOB, LMV and motorcycle classes. `Address`, `Add`, and
`Communication Address` blocks can supply address, pincode, and recognised city
and state names. Small OCR label errors such as `Chasis No`, `AddFlat`, `DOB04`,
and `PIN400067` are handled without guessing identifier characters.

An accident is not inferred from a policy. A supporting note can use labels such
as `Accident Date`, `Accident Time: 09:30 PM`, `Accident Place`, `Cause of Damage`,
`Number of Occupants`, `Occupant Names`, `Estimated Repair Cost`, `Claimed Amount`,
`Accident Description`, `Driver Relationship`, `Under Influence`, and declaration
date/place. Third-party details require manual input. Full addresses
and descriptions map to the first corresponding PDF line; second-line widgets
are not automatically duplicated. Multiple applicable licence classes remain
choices for the user rather than selecting one automatically.

Labelled hospital admission notes and provisional estimates also support health
claim intimation: patient and policyholder names, separate DOB boxes, age,
residential address, policy/card numbers, admission date, hospital/provider
details, diagnosis, planned treatment, estimated expenses and stay, and patient,
intimating-person and admitting-doctor contacts. Combined labels and wrapped
values are supported; expense-table amounts are matched by their coordinates.
Document issue date/place supply the demo declaration fields for review.
Hospital/doctor names, city, pincode and medical-cost breakdown can also map into
motor forms. Actual hospitalization days and ambulance reimbursement require
explicit source labels; an estimate does not supply actual days or a claimed
amount. Addresses that exceed motor-form boxes still require shortening before
export.

The editable my:Optima Secure and SBI `7_Claim_Form` templates also use
section-aware mappings. Patient, primary insured, driver, bank, witness and
related-person fields are kept separate. Health policy schedules expose the
insured members as patient choices; the selected patient's medical documents
supply dates, hospital details, expense categories and itemised bill rows.
If the bills identify one patient, the review starts with that patient. When bills
identify different patients, choose a patient at the top of the review or by voice.
Repeated patient-name fields stay in sync, and source-derived medical values
refresh without erasing deliberate edits.
A patient who does not match the uploaded policy remains a visible warning.

Final hospital billing statements support wrapped bill issuers, separate
hospitalisation/ambulance/pre-/post-hospitalisation expense categories, explicit
zero amounts, admission/discharge dates and bill-by-bill amounts. Estimates,
policy premiums, coverage limits and settlement payments are kept distinct.
Statement totals are checked against itemised bills; a target with too few bill
rows reports the overflow. Missing bank details and claim declarations remain
manual. Attachment checklist selections are not inferred from unrelated labels.

Optima Part B also reads the discharge and claim information sheet for matching
patients. It supplies hospital and doctor details, admission and discharge times,
diagnosis and procedure codes, and the explicitly stated claimed amount. Hospital
signatures and seals remain manual.

PDF export preserves editable text, checkbox and radio controls, including
clearing selections and PDF choice names containing spaces. Printed date boxes
receive the appropriate six/eight digits while reviewed dates stay readable.
If a modern policy number exceeds an older template's character boxes, the
filled copy uses one text area instead of truncating the identifier. Source PDFs
are never modified; certification and digital signing remain manual.

Upload `Manav pic new.jpg` and `Manav Signature.jpg` in the same supporting-document
upload area as the PDFs. Their filenames identify the portrait and signature;
these two uploads bypass OCR. The latest uploaded image of each kind maps
automatically to the form's photo and insured/applicant signature placeholders.
No separate photo/signature options are needed. Hospital, employee and institution
signature/stamp boxes are excluded. Uploaded image bytes remain private in session
memory and are embedded locally in the exported PDF while other fields stay
editable. A signature image is an appearance, not a cryptographic digital signature.

## Run locally

Prerequisites: Python 3.11 (selected by `.python-version`), [uv](https://docs.astral.sh/uv/), and Node.js.

```powershell
uv sync
npm install
```

Start the backend and frontend in separate terminals:

```powershell
uv run python main.py
```

```powershell
npm run dev
```

Open `http://127.0.0.1:5173`. The API and OpenAPI page are at `http://127.0.0.1:8000` and `http://127.0.0.1:8000/docs`.

## Prepare models before going offline

Model download is never performed at application startup. While connected to the internet, run this once:

```powershell
uv run python scripts/cache_models.py
```

If another virtual environment is already activated, either deactivate it first or use
`uv run --active python scripts/cache_models.py`. The warning that an active environment
such as `.venv312` does not match the project `.venv` only means uv selected the project
environment; it is not a model-download failure.

It stores PaddleOCR and Faster-Whisper weights below `.models/`, which is intentionally git-ignored. Confirm `/api/health` reports both `paddle_model_cached` and `whisper_model_cached` as `true`, then disconnect Wi-Fi and test an image upload plus microphone command.

To force both cached model packages to load with network access disabled and run a
synthetic OCR inference check:

```powershell
uv run python scripts/verify_offline_models.py
```

Text-only digital PDFs and the fabricated demo work even when OCR weights are absent. PDFs containing images require cached OCR weights, including mixed text/image documents. Direct form editing and Gemini Live voice do not require Faster-Whisper weights.

## Gemini Live voice

Set `DOCUVOICE_GEMINI_API_KEY` in `.env` and restart the backend. `GEMINI_API_KEY`
and `GOOGLE_API_KEY` are also accepted. Voice defaults to `gemini-3.8-live`; override
it with `DOCUVOICE_GEMINI_LIVE_MODEL`. `DOCUVOICE_GEMINI_MODEL` is a separate setting
for the older optional text service. No mode toggle is needed.

After uploading a form, tap **Talk to fill**, allow microphone access, and speak
naturally. The browser streams mono PCM audio through the backend to Gemini,
plays spoken replies, shows transcripts, and updates the form from tool results.
The API key stays on the backend. Gemini receives the current field definitions,
choices and values, including extracted personal details in those fields; uploaded
files and raw OCR text remain local. End the microphone session with **Stop voice**.

All discovered writable text, textarea, email, date, dropdown, radio and checkbox
fields are available to voice, including fields without a recognized semantic
mapping. Gemini uses exact schema keys and the backend enforces read-only flags,
choices and field-length limits. Dates are saved as `DD/MM/YYYY`. Ambiguous labels,
names, dates and identifiers need spoken clarification and manual review.
Voice dates accept `05082026`, `5th August 2026`, `05/08/2026`, and explicit
`05 day 08 month 2026 year` wording. Compact digits use `DDMMYYYY`; incomplete
or impossible dates are rejected without changing the saved field.
Photo and insured/applicant signature placeholders appear as read-only image
fields and are populated from the named uploads. Other PDF pushbuttons,
attachment controls and digital-signature operations are not editable through voice.

Voice reads blank optional fields separately from missing required fields and
refreshes form status before answering. The interface supports direct editing of
form fields and Gemini Live voice; it has no typed-command input or preset buttons.

Connection failure, missing credentials, quota errors or a response timeout stop
voice and show a message while preserving local form state. Direct form editing
and PDF export continue to work. Reconnect explicitly with the voice
button; conversations are not automatically resumed after disconnecting.
The local Faster-Whisper transcription endpoint remains available for existing
API clients; the floating UI microphone uses Gemini Live.

## Project structure

```text
backend/
  app.py                 FastAPI routes and WebSocket command channel
  models.py              Pydantic contracts and provenance models
  schemas/               Versioned local insurance form definitions
  services/
    ocr.py               Digital PDF extraction and lazy PaddleOCR adapter
    extraction.py        Deterministic identity-document rules
    forms.py             Local schema loading and conflict-safe mapping
    validation.py        PAN, Aadhaar, date, required, and cross-doc checks
    voice.py             Local intents, slots, and Faster-Whisper adapter
    pdf.py               AcroForm inspection and original-template filling
    online.py            Optional AI service interface
src/                     Responsive React review application
scripts/cache_models.py  Explicit development-time model download
tests/                   Offline unit and API flow tests
```

## Verification

```powershell
uv run pytest -q
uv run ruff check backend tests scripts main.py
npm run lint
npm run build
```

## Privacy and scope

- The demo data is fabricated. Do not use production identity documents in the college demonstration.
- API keys remain backend-only and are not part of frontend bundles.
- Uploaded identity and form bytes are processed in memory; this MVP does not persist or log their contents.
- OCR scores are shown as recognition indicators, not calibrated probabilities.
- Conflicting document values are left unresolved for the user instead of being selected automatically.
- Sessions are intentionally in-memory for the single-machine demo and reset when the backend restarts.

## AcroForm scope

The current form-upload workflow intentionally accepts only PDFs with AcroForm fields. Flat or scanned blank forms return a clear validation error and leave the current session unchanged. Existing vendor field names are retained for export while a separate semantic key is used for document mapping, so fields such as `insured_pan` can receive extracted `pan_number` data without changing the original PDF structure.
