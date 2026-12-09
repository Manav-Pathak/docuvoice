import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from google.genai import types
from starlette.websockets import WebSocketDisconnect

import backend.app as app_module
from backend.models import (
    FormFieldDefinition,
    FormSchema,
    FormState,
    FormValue,
    UpdateFieldRequest,
)
from backend.services.live import (
    FormLiveTools,
    failure_message,
    live_config,
    relay_live,
)
from backend.state import session_store


@pytest.fixture
def live_form():
    schema = FormSchema(
        id="synthetic-live",
        title="Synthetic voice test",
        description="No personal data",
        fields=[
            FormFieldDefinition(
                key="name", label="Name", section="Person", required=True
            ),
            FormFieldDefinition(
                key="notes", label="Notes", section="Person", field_type="textarea"
            ),
            FormFieldDefinition(
                key="email", label="Email", section="Person", field_type="email"
            ),
            FormFieldDefinition(
                key="birth", label="Birth date", section="Person", field_type="date"
            ),
            FormFieldDefinition(
                key="pin",
                label="Pincode",
                section="Person",
                semantic_key="pincode",
                max_length=6,
            ),
            FormFieldDefinition(
                key="choice",
                label="Choice",
                section="Person",
                field_type="select",
                options=["One", "Two"],
            ),
            FormFieldDefinition(
                key="radio",
                label="Radio",
                section="Person",
                field_type="radio",
                options=["A", "B"],
            ),
            FormFieldDefinition(
                key="consent",
                label="Consent",
                section="Person",
                field_type="checkbox",
                options=["Yes"],
            ),
            FormFieldDefinition(
                key="locked", label="Locked", section="Person", read_only=True
            ),
        ],
    )
    state = session_store.create()
    form = FormState(
        schema_id=schema.id,
        title=schema.title,
        fields={
            field.key: FormValue(value="Test Person" if field.key == "name" else "")
            for field in schema.fields
        },
    )
    session_store.select_local_schema(state.id, schema, form)
    tools = FormLiveTools(
        get_state=lambda: session_store.get(state.id),
        get_schema=app_module.schema_for_session,
        save_field=lambda key, value: app_module.update_field(
            state.id, key, UpdateFieldRequest(value=value)
        ),
        validate=lambda: app_module.validate_session(state.id),
    )
    return state.id, tools


def test_live_status_reports_blank_optional_fields_and_fresh_manual_edits(live_form):
    session_id, tools = live_form
    status = tools.status()
    assert status["missing_required_fields"] == []
    assert "notes" in status["blank_fields"]
    assert not next(field for field in status["fields"] if field["key"] == "locked")[
        "editable"
    ]
    app_module.update_field(
        session_id, "notes", UpdateFieldRequest(value="Typed in the UI")
    )
    assert "notes" not in tools.status()["blank_fields"]
    assert "raw_text" not in str(status)


@pytest.mark.parametrize(
    "key,value,expected",
    [
        ("notes", "User supplied notes", "User supplied notes"),
        ("email", "test@example.test", "test@example.test"),
        ("birth", "17 June 1998", "17/06/1998"),
        ("pin", "four zero zero zero five six", "400056"),
        ("choice", "two", "Two"),
        ("radio", "b", "B"),
        ("consent", "true", "Yes"),
        ("consent", "false", ""),
        ("name", "", ""),
    ],
)
def test_live_updates_all_supported_controls(live_form, key, value, expected):
    session_id, tools = live_form
    result, event = tools.execute("update_field", {"field_key": key, "value": value})
    assert result["saved_value"] == expected
    assert event["session"]["form"]["fields"][key]["value"] == expected
    assert session_store.get(session_id).form.fields[key].value == expected


@pytest.mark.parametrize(
    "spoken,expected",
    [
        ("05082026", "05/08/2026"),
        ("5th august 2026", "05/08/2026"),
        ("5TH August 2026", "05/08/2026"),
        ("5 August 2026", "05/08/2026"),
        ("05/08/2026", "05/08/2026"),
        ("2026-08-05", "05/08/2026"),
        ("05 day 08 month 2026 year", "05/08/2026"),
        ("zero five zero eight two zero two six", "05/08/2026"),
        ("0 5 0 8 2 0 2 6", "05/08/2026"),
        ("29022024", "29/02/2024"),
    ],
)
def test_live_date_formats_save_the_same_calendar_date(live_form, spoken, expected):
    session_id, tools = live_form
    result, event = tools.execute(
        "update_field", {"field_key": "birth", "value": spoken}
    )
    assert result["saved_value"] == expected
    assert event["session"]["form"]["fields"]["birth"]["value"] == expected
    assert session_store.get(session_id).form.fields["birth"].value == expected


@pytest.mark.parametrize(
    "spoken",
    [
        "31022026",
        "29022025",
        "05132026",
        "00/08/2026",
        "31st February 2026",
        "5th August",
        "August 2026",
        "2026",
        "nonsense",
    ],
)
def test_invalid_or_incomplete_dates_preserve_the_previous_value(live_form, spoken):
    session_id, tools = live_form
    tools.execute("update_field", {"field_key": "birth", "value": "17 June 1998"})
    before = session_store.get(session_id).model_dump()
    with pytest.raises(ValueError):
        tools.execute("update_field", {"field_key": "birth", "value": spoken})
    assert session_store.get(session_id).model_dump() == before


@pytest.mark.parametrize(
    "key,value",
    [
        ("locked", "overwrite"),
        ("missing", "unknown"),
        ("choice", "Three"),
        ("pin", "1234567"),
        ("birth", "nonsense"),
        ("consent", "maybe"),
        ("pin", 123456),
    ],
)
def test_live_rejects_invalid_edits_without_mutation(live_form, key, value):
    session_id, tools = live_form
    before = session_store.get(session_id).model_dump()
    with pytest.raises((ValueError, TypeError)):
        tools.execute("update_field", {"field_key": key, "value": value})
    assert session_store.get(session_id).model_dump() == before


def test_config_is_accepted_by_installed_sdk_and_does_not_send_raw_documents(live_form):
    _, tools = live_form
    config = types.LiveConnectConfig(**live_config(tools))
    assert config.response_modalities == [types.Modality.AUDIO]
    assert config.input_audio_transcription.language_codes == ["en", "hi"]
    assert (
        config.realtime_input_config.automatic_activity_detection.start_of_speech_sensitivity
        == types.StartSensitivity.START_SENSITIVITY_LOW
    )
    assert "Speak only English or Hindi" in config.system_instruction
    assert "Ignore background noise and other speakers" in config.system_instruction
    assert "raw_text" not in config.system_instruction
    assert all(
        declaration.behavior == types.Behavior.BLOCKING
        for tool in config.tools
        for declaration in tool.function_declarations
    )


def test_missing_key_and_disallowed_origin_preserve_typed_commands(
    live_form, monkeypatch
):
    session_id, _ = live_form
    monkeypatch.setattr(app_module.settings, "gemini_api_key", None)
    with TestClient(app_module.app) as client:
        with client.websocket_connect(f"/ws/sessions/{session_id}/live") as socket:
            assert socket.receive_json()["type"] == "error"
        result = client.post(
            f"/api/sessions/{session_id}/voice/command",
            json={"transcript": "Change my name to Typed Person"},
        )
        assert result.status_code == 200
        assert (
            result.json()["session"]["form"]["fields"]["name"]["value"]
            == "Typed Person"
        )
        with (
            pytest.raises(WebSocketDisconnect) as rejected,
            client.websocket_connect(
                f"/ws/sessions/{session_id}/live",
                headers={"origin": "https://untrusted.example"},
            ),
        ):
            pass
        assert rejected.value.code == 1008


def test_relay_handles_multiple_turns_tools_audio_and_transcripts(live_form):
    _, tools = live_form

    async def run():
        inbound = asyncio.Queue()
        received = []
        responses = []

        class Socket:
            async def receive(self):
                return await inbound.get()

            async def send_json(self, message):
                received.append(message)
                if message["type"] == "preview":
                    inbound.put_nowait({
                        "type": "websocket.receive",
                        "text": json.dumps({
                            "type": "preview_result",
                            "request_id": message["request_id"],
                            "error": "Address line 1 exceeds the available boxes. Shorten it before exporting.",
                        }),
                    })

            async def send_bytes(self, data):
                assert data == b"\x00\x00"
                inbound.put_nowait({"type": "websocket.disconnect"})

            async def close(self):
                pass

        class Live:
            turn = 0

            async def send_realtime_input(self, **kwargs):
                pass

            async def send_tool_response(self, **kwargs):
                responses.extend(kwargs["function_responses"])

            async def receive(self):
                self.turn += 1
                if self.turn == 1:
                    yield types.LiveServerMessage(
                        tool_call=types.LiveServerToolCall(
                            function_calls=[
                                types.FunctionCall(
                                    id="first",
                                    name="update_field",
                                    args={
                                        "field_key": "notes",
                                        "value": "Spoken notes",
                                    },
                                ),
                                types.FunctionCall(
                                    id="bad",
                                    name="update_field",
                                    args={"field_key": "locked", "value": "Denied"},
                                ),
                                types.FunctionCall(id="export", name="preview_pdf"),
                            ]
                        )
                    )
                elif self.turn == 2:
                    yield types.LiveServerMessage(
                        server_content=types.LiveServerContent(
                            input_transcription=types.Transcription(text="Hello"),
                            output_transcription=types.Transcription(
                                text="Updated notes"
                            ),
                            model_turn=types.Content(
                                parts=[
                                    types.Part(
                                        inline_data=types.Blob(
                                            data=b"\x00\x00",
                                            mime_type="audio/pcm;rate=24000",
                                        )
                                    )
                                ]
                            ),
                            turn_complete=True,
                        )
                    )
                else:
                    await asyncio.Event().wait()

        live = Live()

        class Connection:
            async def __aenter__(self):
                return live

            async def __aexit__(self, *args):
                pass

        class Client:
            def __init__(self, **kwargs):
                self.aio = SimpleNamespace(
                    live=SimpleNamespace(connect=lambda **kwargs: Connection()),
                    aclose=self.close,
                )

            async def close(self):
                pass

        await asyncio.wait_for(
            relay_live(
                Socket(), "fake-key", "gemini-3.8-live", tools, client_factory=Client
            ),
            2,
        )
        assert any(message.get("type") == "state" for message in received)
        assert {
            message.get("role")
            for message in received
            if message["type"] == "transcript"
        } == {"user", "assistant"}
        assert responses[0].response["saved_value"] == "Spoken notes"
        assert "error" in responses[1].response
        assert responses[2].response == {
            "error": "Address line 1 exceeds the available boxes. Shorten it before exporting.",
        }
        assert tools.get_state().form.fields["locked"].value == ""

    asyncio.run(run())


def test_provider_failure_returns_safe_error_and_preserves_form(live_form):
    _, tools = live_form
    before = tools.get_state().model_dump()

    async def run():
        messages = []

        class Socket:
            async def send_json(self, message):
                messages.append(message)

            async def close(self):
                pass

        class Connection:
            async def __aenter__(self):
                raise RuntimeError("A provider error that must not be exposed")

            async def __aexit__(self, *args):
                pass

        class Client:
            def __init__(self, **kwargs):
                self.aio = SimpleNamespace(
                    live=SimpleNamespace(connect=lambda **kwargs: Connection()),
                    aclose=self.close,
                )

            async def close(self):
                pass

        await relay_live(
            Socket(), "fake-key", "gemini-3.8-live", tools, client_factory=Client
        )
        assert messages == [
            {"type": "error", "message": failure_message(RuntimeError())}
        ]

    asyncio.run(run())
    assert tools.get_state().model_dump() == before
