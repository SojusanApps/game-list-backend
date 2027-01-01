"""Tests for the migration that adds more stores to GameMedia.

The migration already ran when the test database was set up, and the current model shape matches what it
expects, so its functions are called directly with the real `django.apps.apps` registry.
"""

import importlib

import pytest
from django.apps import apps
from django.urls import reverse
from django.utils import translation
from rest_framework.test import APIClient

from game_list.games.models import GameMedia

_migration = importlib.import_module("game_list.games.migrations.0011_add_more_game_media")
ADDED_NAMES = set(_migration.GAME_MEDIA_NAMES)


def _names_en() -> list[str | None]:
    return list(GameMedia.objects.values_list("name_en", flat=True))


def _physical_copy_name_pl() -> str | None:
    name_pl: str | None = GameMedia.objects.values_list("name_pl", flat=True).get(name_en="Physical copy")
    return name_pl


@pytest.mark.django_db()
@pytest.mark.parametrize(("language", "physical_copy"), [("en", "Physical copy"), ("pl", "Wersja pudełkowa")])
def test_api_lists_added_stores_in_both_languages(language: str, physical_copy: str) -> None:
    """The stores keep their name in every language, the physical copy is translated."""
    # The request activates its language for the whole thread; `override` restores the previous one for other tests.
    with translation.override(language):
        response = APIClient().get(reverse("games:game-medias-list"), headers={"accept-language": language})

    names = {media["name"] for media in response.json()["results"]}
    assert names >= ADDED_NAMES | {"Steam", physical_copy}


@pytest.mark.django_db()
def test_populate_keeps_rows_added_by_hand() -> None:
    """A store or a Polish name somebody already added in the admin panel is neither duplicated nor overwritten."""
    GameMedia.objects.filter(name_en__in=ADDED_NAMES).delete()
    by_hand = GameMedia.objects.create(name_en="Battle.net")
    GameMedia.objects.filter(name_en="Physical copy").update(name_pl="Pudełko")

    _migration.populate_more_game_media(apps, None)

    names = _names_en()
    assert set(names) >= ADDED_NAMES
    assert len(names) == len(set(names))
    assert GameMedia.objects.get(name_en="Battle.net").pk == by_hand.pk
    assert _physical_copy_name_pl() == "Pudełko"


@pytest.mark.django_db()
def test_remove_deletes_only_the_added_stores() -> None:
    """Reverting removes the added stores and the Polish name, and leaves the older rows."""
    before = set(_names_en())

    _migration.remove_more_game_media(apps, None)

    assert set(_names_en()) == before - ADDED_NAMES
    assert _physical_copy_name_pl() is None
