"""Rating words that only look the same are refused, so no two buttons look identical but mean different things.

Letters are written as escapes so the look-alikes are visible in the source (for example, Cyrillic small o is 043e).
"""

import pytest
from django.core.exceptions import ValidationError

from core.models import LOOK_ALIKE_WORDS_ERROR, CustomRatingScaleVersion

SETTINGS_URL = "/accounts/rating-scale/"
CYRILLIC_GOOD = "g\u043e\u043ed"  # "good" with Cyrillic o's
GREEK_OKAY = "\u03bfkay"  # "okay" with a Greek omicron
CYRILLIC_CAPS_HOT = "\u041d\u041e\u0422"  # "HOT" written in Cyrillic capitals


@pytest.mark.parametrize(
    "words",
    [
        ["good", CYRILLIC_GOOD],
        ["okay", GREEK_OKAY],
        ["hot", CYRILLIC_CAPS_HOT],  # case doesn't matter, like plain repeats
        ["great", "GOOD", CYRILLIC_GOOD],
    ],
)
def test_look_alike_words_are_caught(words):
    """Words that read the same once look-alike letters count as Latin ones are flagged."""
    assert CustomRatingScaleVersion.has_look_alikes(words)


@pytest.mark.parametrize(
    "words",
    [
        ["bad", "okay", "good", "great"],
        ["\u043d\u0435\u0442", "\u0434\u0430"],  # Russian words, different from each other
        ["\u043a\u043e\u0442", "\u0441\u043e\u043a"],  # Cyrillic words made of look-alike letters, still different
        ["good", "g\u00f6\u00f6d"],  # accented letters are their own letters, not look-alikes
        ["\u03ba\u03b1\u03bb\u03cc", "\u03c7\u03ac\u03bb\u03b9"],  # Greek words
    ],
)
def test_different_words_are_not_look_alikes(words):
    """Words in any one alphabet, or with letters that look different, are left alone."""
    assert not CustomRatingScaleVersion.has_look_alikes(words)


@pytest.mark.django_db
def test_model_refuses_look_alike_words(user):
    """No code path can store look-alike words."""
    with pytest.raises(ValidationError, match="different alphabets"):
        CustomRatingScaleVersion.objects.save_words(user, ["bad", "good", CYRILLIC_GOOD])
    assert not CustomRatingScaleVersion.objects.filter(user=user).exists()


@pytest.mark.django_db
def test_settings_page_explains_look_alike_words(client, user):
    """The settings page says why the words weren't saved and keeps what was typed."""
    client.force_login(user)

    response = client.post(SETTINGS_URL, {"preference": "custom", "words": ["great", CYRILLIC_GOOD, "good"]})

    html = response.content.decode()
    assert LOOK_ALIKE_WORDS_ERROR in html
    assert CYRILLIC_GOOD in html
    assert not CustomRatingScaleVersion.objects.filter(user=user).exists()


@pytest.mark.django_db
def test_settings_page_saves_words_in_another_alphabet(client, user):
    """Words written wholly in another alphabet save as usual."""
    client.force_login(user)

    client.post(
        SETTINGS_URL,
        {
            "preference": "custom",
            "words": ["\u043e\u0442\u043b\u0438\u0447\u043d\u043e", "\u043f\u043b\u043e\u0445\u043e"],
        },
    )

    assert CustomRatingScaleVersion.objects.current_for(user).words == [
        "\u043f\u043b\u043e\u0445\u043e",
        "\u043e\u0442\u043b\u0438\u0447\u043d\u043e",
    ]
