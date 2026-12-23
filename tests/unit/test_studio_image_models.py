"""Router model lists keep the owners' combos (aliases) inside the cap."""

from __future__ import annotations

import httpx
import pytest

from ve_api.studio.production import MAX_MODELS, RouterTestError, list_models


def test_a_combo_after_the_cap_is_still_listed_first() -> None:
    data = [{"id": f"provider/model-{i:04d}", "owned_by": "provider"} for i in range(600)]
    data.append({"id": "image", "owned_by": "combo"})
    client = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"data": data}))
    )

    models = list_models(client, "http://router.invalid/v1", "key")

    assert len(models) == MAX_MODELS
    assert models[0] == "image"


def test_a_chat_only_model_is_refused_as_the_image_model() -> None:
    data = [{"id": "main", "owned_by": "combo", "output_modalities": ["text"]}, {"id": "image"}]
    client = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"data": data}))
    )

    with pytest.raises(RouterTestError, match=r"image\.model_not_image"):
        list_models(client, "http://router.invalid/v1", "key", "main")
    assert list_models(client, "http://router.invalid/v1", "key", "image") == ["main", "image"]
