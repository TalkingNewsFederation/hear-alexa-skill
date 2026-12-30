from __future__ import annotations


def speech_of(response: dict) -> str:
    return (response.get("outputSpeech") or {}).get("ssml", "")


def bind_session(handler_input, session: dict) -> None:
    def set_session(value: dict) -> None:
        session.clear()
        session.update(value)

    handler_input.attributes_manager.get_session_attributes = lambda: session
    handler_input.attributes_manager.set_session_attributes = set_session
