from __future__ import annotations

import dataclasses
import unittest
from pathlib import Path

from app.engines.base import (
    EngineErrorEvent,
    EngineState,
    EngineStateEvent,
    RealtimeTranslatorEngine,
    TranscriptDelta,
    TranscriptFinal,
    parse_engine_state,
)
from app.engines.openai_compatible import OpenAICompatibleAdapter
from app.engines.registry import EngineRegistry, UnsupportedLanguagePairError
from app.session_manager import SessionController, SessionManager

ROOT = Path(__file__).resolve().parents[2]


class EngineAbstractionTests(unittest.TestCase):
    def test_abc_contract_rejects_incomplete_subclasses(self) -> None:
        class IncompleteEngine(RealtimeTranslatorEngine):
            pass

        with self.assertRaises(TypeError):
            IncompleteEngine()

    def test_event_contracts_have_no_metering_fields(self) -> None:
        forbidden = {
            "cost",
            "cost_rmb",
            "input_tokens",
            "output_tokens",
            "summary_tokens",
            "total_tokens",
            "usage",
            "usage_stats",
        }
        for event_type in (
            TranscriptDelta,
            TranscriptFinal,
            EngineStateEvent,
            EngineErrorEvent,
        ):
            with self.subTest(event=event_type.__name__):
                fields = {field.name for field in dataclasses.fields(event_type)}
                self.assertFalse(fields & forbidden)

    def test_seven_state_contract_rejects_unknown_strings(self) -> None:
        self.assertEqual({state.value for state in EngineState}, {
            "idle",
            "connecting",
            "ready",
            "reconnecting",
            "auth_error",
            "quota_error",
            "closed",
        })
        self.assertEqual(parse_engine_state("ready"), EngineState.READY)
        with self.assertRaises(ValueError):
            parse_engine_state("pretending_ready")

    def test_openai_compatible_skeleton_obeys_contract_without_sdk(self) -> None:
        engine = OpenAICompatibleAdapter(target_lang="zh", source_lang="en")
        self.assertFalse(engine.connect())
        self.assertEqual(engine.current_state, EngineState.AUTH_ERROR)
        self.assertFalse(engine.send_audio_chunk(b"\x00" * 1_600))
        self.assertEqual(engine.session_update_count, 0)
        engine.close()
        self.assertEqual(engine.current_state, EngineState.CLOSED)


class EngineRegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = EngineRegistry(ROOT / "config" / "provider_catalog.json")

    def test_required_eight_languages_and_auto_are_declared(self) -> None:
        catalog = self.registry.get_catalog()
        qwen = catalog["providers"]["qwen"]
        expected = {"zh", "en", "fr", "es", "it", "ja", "ko", "de"}
        self.assertTrue(expected.issubset(qwen["target_languages"]))
        self.assertTrue(expected | {"auto"} <= set(qwen["source_languages"]))
        self.assertEqual(qwen["source_detection"], "automatic")
        self.assertIn("workspace_id_is_required_in_the_private_maas_hostname", qwen["limitations"])

    def test_two_experimental_bidirectional_routes_are_catalogued_as_zh_en_only(self) -> None:
        providers = self.registry.get_catalog()["providers"]
        aidge = providers["aidge_bidirectional"]
        split = providers["paraformer_qwen_mt"]
        self.assertEqual(aidge["source_detection"], "automatic_bidirectional")
        self.assertEqual(split["source_detection"], "automatic_bidirectional")
        self.assertEqual(set(split["source_languages"]), {"auto", "zh", "en"})
        self.assertEqual(set(split["target_languages"]), {"zh", "en"})
        self.assertFalse(split["default"])
        self.assertIn("experimental", split["limitations"])

    def test_valid_pairs_create_engine_and_invalid_pairs_fail_before_creation(self) -> None:
        created: list[OpenAICompatibleAdapter] = []

        def factory(**kwargs: object) -> OpenAICompatibleAdapter:
            engine = OpenAICompatibleAdapter(**kwargs)  # type: ignore[arg-type]
            created.append(engine)
            return engine

        self.registry.register("qwen", factory)
        engine = self.registry.create_engine(
            "qwen",
            source_lang="auto",
            target_lang="fr",
        )
        self.assertIs(engine, created[0])

        with self.assertRaises(UnsupportedLanguagePairError) as raised:
            self.registry.create_engine(
                "qwen",
                source_lang="xx",
                target_lang="yy",
            )
        self.assertEqual(raised.exception.http_status, 400)
        self.assertEqual(len(created), 1)

    def test_unknown_provider_returns_structured_400_error(self) -> None:
        with self.assertRaises(UnsupportedLanguagePairError) as raised:
            self.registry.validate_language_pair("missing", "en", "zh")
        self.assertEqual(raised.exception.code, "unsupported_language_pair")
        self.assertEqual(raised.exception.as_dict()["error"], "unsupported_language_pair")


class _LifecycleEngine:
    def __init__(self, close_states: list[EngineState] | None = None) -> None:
        self.current_state = EngineState.IDLE
        self.session_update_count = 0
        self.connect_calls = 0
        self.close_calls = 0
        self._close_states = list(close_states or [EngineState.CLOSED])

    def connect(self) -> bool:
        self.connect_calls += 1
        self.current_state = EngineState.READY
        self.session_update_count += 1
        return True

    def send_audio(self, _pcm_bytes: bytes) -> bool:
        return self.current_state == EngineState.READY

    def close(self) -> None:
        self.close_calls += 1
        if self._close_states:
            self.current_state = self._close_states.pop(0)
        else:
            self.current_state = EngineState.CLOSED

    def state_event(self) -> dict[str, str]:
        return {
            "type": "engine_state",
            "state": self.current_state.value,
            "reason": "",
        }


class SessionControllerLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_incomplete_close_keeps_engine_until_retry_reaches_closed(self) -> None:
        manager = SessionManager(lambda: False)
        manager.add_client("main", object())
        old_engine = _LifecycleEngine(
            [
                EngineState.RECONNECTING,
                EngineState.RECONNECTING,
                EngineState.CLOSED,
            ]
        )
        created: list[_LifecycleEngine] = []

        def factory() -> _LifecycleEngine:
            engine = old_engine if not created else _LifecycleEngine()
            created.append(engine)
            return engine

        controller = SessionController("main", manager, factory)
        manager.register_controller("main", controller)

        self.assertTrue(await controller.start())
        await controller.stop()
        self.assertIs(controller.engine, old_engine)
        self.assertTrue(controller.close_incomplete)
        self.assertEqual(manager.current_state_event("main")["state"], "reconnecting")
        old_engine.current_state = EngineState.READY
        self.assertFalse(manager.route_audio_frame("main", b"\x00" * 1_600))
        old_engine.current_state = EngineState.RECONNECTING

        self.assertFalse(await controller.start())
        self.assertEqual(len(created), 1)
        self.assertEqual(old_engine.connect_calls, 1)
        self.assertEqual(old_engine.close_calls, 2)
        self.assertIs(controller.engine, old_engine)

        self.assertTrue(await controller.start())
        replacement = created[-1]
        self.assertIsNot(replacement, old_engine)
        self.assertEqual(len(created), 2)
        self.assertEqual(old_engine.close_calls, 3)
        self.assertEqual(old_engine.current_state, EngineState.CLOSED)
        self.assertEqual(replacement.connect_calls, 1)
        self.assertIs(controller.engine, replacement)
        self.assertEqual(manager.current_state_event("main")["state"], "ready")

    async def test_incomplete_channel_close_blocks_other_channel_upstream(self) -> None:
        manager = SessionManager(lambda: False)
        manager.add_client("en", object())
        manager.add_client("zh", object())
        old_engine = _LifecycleEngine(
            [EngineState.RECONNECTING, EngineState.CLOSED]
        )
        replacement = _LifecycleEngine()
        created: list[_LifecycleEngine] = []

        def en_factory() -> _LifecycleEngine:
            created.append(old_engine)
            return old_engine

        def zh_factory() -> _LifecycleEngine:
            created.append(replacement)
            return replacement

        en_controller = SessionController("en", manager, en_factory)
        zh_controller = SessionController("zh", manager, zh_factory)
        manager.register_controller("en", en_controller)
        manager.register_controller("zh", zh_controller)

        await manager.activate_channel("en")
        self.assertEqual(manager.active_channel, "en")
        self.assertTrue(await en_controller.start())
        await manager.activate_channel("zh")
        self.assertEqual(manager.active_channel, "en")
        self.assertFalse(await zh_controller.start())
        self.assertEqual(created, [old_engine])
        self.assertIs(manager.controller("en").engine, old_engine)  # type: ignore[union-attr]

        await manager.activate_channel("zh")
        self.assertEqual(manager.active_channel, "zh")
        self.assertTrue(await zh_controller.start())
        self.assertEqual(created, [old_engine, replacement])
        self.assertEqual(old_engine.close_calls, 2)
        self.assertEqual(replacement.connect_calls, 1)
        self.assertIs(zh_controller.engine, replacement)


if __name__ == "__main__":
    unittest.main()
