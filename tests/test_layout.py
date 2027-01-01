import numpy as np
import pytest
from conftest import SAMPLE

from daily_notes.content.message import parse_message
from daily_notes.errors import ConfigError, LayoutError
from daily_notes.renderer.artwork import draw_scene
from daily_notes.renderer.layout import (
    MIN_ATTRIBUTION,
    compute_layout,
    compute_pages,
    find_problems,
)
from daily_notes.templates import Template, load_template, template_names

LONG = (
    "Nobody tells you that healing is mostly ordinary.\n\nIt is making the bed. It is answering "
    "one message. It is eating lunch by the window, and noticing the light.\n\nYou won't feel it "
    "happening. But one day you will look back and realize you have been carrying less for a while."
)


@pytest.mark.parametrize("name", template_names())
@pytest.mark.parametrize("text", ["Breathe.", SAMPLE, LONG, "Café — naïve, “yes”… Işık!"])
def test_every_word_is_placed_inside_the_safe_area(name, text):
    template, message = load_template(name), parse_message(text)
    layout = compute_layout(message, template)
    assert [w.text for w in layout.words] == text.split()
    assert find_problems(layout, template) == []
    left, top, right, bottom = template.safe_area.box
    for word in layout.words:
        a, b, c, d = layout.on_canvas(word)
        assert left <= a and top <= b and c <= right and d <= bottom


def test_paragraph_and_line_breaks_are_kept():
    template = load_template("sticky-note")
    layout = compute_layout(parse_message("a b\nc\n\nd"), template)
    assert [w.line for w in layout.words] == [0, 0, 1, 2]
    first, second, third = layout.baselines
    assert third - second > second - first


def test_text_shrinks_with_length_but_never_below_the_minimum():
    template = load_template("sticky-note")
    short = compute_layout(parse_message("Keep going."), template).font_size
    long = compute_layout(parse_message(LONG), template).font_size
    assert template.text.size_min <= long < short == template.text.size_max


def test_overlong_message_is_refused_with_advice():
    with pytest.raises(LayoutError, match=r"about \d+ of its 200 words fit"):
        compute_layout(parse_message("word " * 200), load_template("sticky-note"))


def test_unbreakable_word_is_refused():
    with pytest.raises(LayoutError, match="too wide"):
        compute_layout(parse_message("a" * 60), load_template("sticky-note"))


def test_characters_the_font_lacks_are_refused():
    with pytest.raises(LayoutError, match="cannot draw: 🌱"):
        compute_layout(parse_message("Grow 🌱"), load_template("sticky-note"))


def test_layout_is_repeatable():
    template, message = load_template("sticky-note"), parse_message(SAMPLE)
    assert compute_layout(message, template) == compute_layout(message, template)


def test_text_outside_the_safe_area_is_detected():
    template = load_template("sticky-note")
    layout = compute_layout(parse_message(SAMPLE), template)
    tight = template.model_copy(
        update={"safe_area": template.safe_area.model_copy(update={"right": 480})}
    )
    assert any("outside the safe area" in p for p in find_problems(layout, tight))


def test_template_mistakes_are_explained():
    data = load_template("minimal").model_dump()
    data["text"]["font"] = "../../../etc/passwd"
    with pytest.raises(ValueError, match="font file not found"):
        Template.model_validate(data)
    with pytest.raises(ConfigError, match="Available: journal, minimal, sticky-note"):
        load_template("../secrets")


def test_templates_are_named_after_their_files():
    assert [load_template(n).name for n in template_names()] == template_names()


@pytest.mark.parametrize("name", template_names())
def test_the_logo_is_drawn_inside_the_safe_area_and_nowhere_else(name):
    template = load_template(name)
    layout = compute_layout(parse_message(LONG), template)
    assert layout.signature is None
    a, b, c, d = layout.placement.bounds(layout.logo)
    left, top, right, bottom = template.safe_area.box
    assert left <= a and top <= b and c <= right and d <= bottom

    hidden = template.logo.model_copy(update={"opacity": 0})
    bare = template.model_copy(
        update={"branding": template.branding.model_copy(update={"logo": hidden})}
    )
    change = np.abs(draw_scene(template, layout).astype(int) - draw_scene(bare, layout)).max(axis=2)
    ys, xs = np.nonzero(change > 20)
    assert len(xs) > 1000
    assert a - 1 <= xs.min() and xs.max() <= c + 1 and b - 1 <= ys.min() and ys.max() <= d + 1


def test_a_logo_in_the_way_is_detected():
    template = load_template("sticky-note")
    logo = template.logo.model_copy(update={"inset": 400})
    raised = template.model_copy(
        update={"branding": template.branding.model_copy(update={"logo": logo})}
    )
    with pytest.raises(LayoutError, match="overlaps the logo"):
        compute_layout(parse_message(LONG), raised)


def test_text_signature_is_used_without_a_logo():
    template = load_template("sticky-note")
    plain = template.model_copy(
        update={"branding": template.branding.model_copy(update={"logo": None})}
    )
    layout = compute_layout(parse_message(SAMPLE), plain)
    assert layout.logo is None and layout.signature.text == "My Daily Grace Notes"


def test_logo_must_be_in_the_brand_folder():
    data = load_template("minimal").model_dump()
    data["branding"]["logo"]["file"] = "../fonts/kalam/OFL.txt"
    with pytest.raises(ValueError, match="logo file not found"):
        Template.model_validate(data)


@pytest.mark.parametrize("name", template_names())
def test_the_author_is_smaller_than_the_message(name):
    template = load_template(name)
    layout = compute_layout(parse_message(SAMPLE + "\n\n— Isaiah 41:10"), template)
    message = [w.size for w in layout.words if not w.attribution]
    author = [w.size for w in layout.words if w.attribution]
    assert set(message) == {layout.font_size}
    assert len(author) == 3 and len(set(author)) == 1
    assert MIN_ATTRIBUTION <= author[0] < layout.font_size * 0.75


TWO_PAGES = "Be still, and know that I am God.\n— Psalm 46:10\n---\n" + LONG


@pytest.mark.parametrize("name", template_names())
def test_every_page_is_on_the_same_note(name):
    template = load_template(name)
    quote, reflection = compute_pages(parse_message(TWO_PAGES), template)
    assert quote.note == pytest.approx(reflection.note)
    assert quote.logo == pytest.approx(reflection.logo)
    for page in (quote, reflection):
        assert find_problems(page, template) == []


def test_only_a_credited_page_has_a_quotation_mark():
    template = load_template("sticky-note")
    quote, reflection = compute_pages(parse_message(TWO_PAGES), template)
    assert reflection.mark is None
    assert quote.note[1] < quote.mark.ink[1]
    assert quote.mark.ink[3] < min(w.ink[1] for w in quote.words)
    assert compute_layout(parse_message(SAMPLE), template).mark is None
