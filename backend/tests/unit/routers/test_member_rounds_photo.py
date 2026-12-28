"""Optional scorecard photo on honor-system post-a-round."""

from __future__ import annotations

import base64

import pytest

from app.models import GameStateModel, LegacyRound
from tests.unit.routers.test_member_rounds_router import (
    ROSTER,
    STUART,
    _login,
    client,
    db_session,
    group_payload,
)

PHOTO = "data:image/jpeg;base64," + base64.b64encode(b"fake-jpeg-bytes").decode("ascii")


def test_post_round_without_photo_unchanged(client, db_session):
    _login(STUART, "Stuart Gano")
    response = client.post("/players/me/round", json=group_payload())
    assert response.status_code == 201, response.text
    session, _ = db_session
    assert session.query(LegacyRound).count() == 4
    assert session.query(GameStateModel).filter(GameStateModel.scorecard_image.isnot(None)).count() == 0


def test_post_round_with_photo_persists_and_is_retrievable(client, db_session):
    _login(STUART, "Stuart Gano")
    payload = {**group_payload(), "image_base64": PHOTO}
    response = client.post("/players/me/round", json=payload)
    assert response.status_code == 201, response.text
    body = response.json()
    game_id = body.get("game_id")
    assert game_id, body

    session, _ = db_session
    game = session.query(GameStateModel).filter_by(game_id=game_id).one()
    assert game.scorecard_image == PHOTO
    assert all(r.game_id == game_id for r in session.query(LegacyRound).all())

    photo = client.get(f"/games/{game_id}/scorecard-photo")
    assert photo.status_code == 200
    assert photo.content == b"fake-jpeg-bytes"


def test_post_round_ignores_oversize_photo_but_still_saves(client, db_session):
    _login(STUART, "Stuart Gano")
    payload = {**group_payload(), "image_base64": "x" * 2_000_001}
    response = client.post("/players/me/round", json=payload)
    assert response.status_code == 201, response.text
    session, _ = db_session
    assert session.query(LegacyRound).count() == 4
    games = session.query(GameStateModel).all()
    assert all(not g.scorecard_image for g in games)


@pytest.mark.parametrize("image", [None, ""])
def test_post_round_null_or_empty_image_omitted(client, db_session, image):
    _login(STUART, "Stuart Gano")
    payload = group_payload()
    if image is not None:
        payload["image_base64"] = image
    response = client.post("/players/me/round", json=payload)
    assert response.status_code == 201, response.text
    session, _ = db_session
    assert session.query(GameStateModel).filter(GameStateModel.scorecard_image.isnot(None)).count() == 0


def test_canonical_post_round_attaches_photo_to_existing_game(client, db_session):
    from app.models import AppConfig

    session, _ = db_session
    session.add(AppConfig(name="round_identity", value={"mode": "canonical", "epoch": 1}))
    session.commit()
    _login(STUART, "Stuart Gano")
    response = client.post(
        "/players/me/round",
        json={**group_payload(), "image_base64": PHOTO},
        headers={"Idempotency-Key": "photo-canonical-1"},
    )
    assert response.status_code == 201, response.text
    game_id = response.json()["game_id"]
    game = session.query(GameStateModel).filter_by(game_id=game_id).one()
    assert game.scorecard_image == PHOTO
