"""The Ontology Graph tab: a deterministic, offline SVG of the existing type payload."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "byo" / "ops" / "static"
ONTOLOGY = (STATIC / "js" / "ontology.js").read_text(encoding="utf-8")
INDEX = (STATIC / "index.html").read_text(encoding="utf-8")
CSS = (STATIC / "style.css").read_text(encoding="utf-8")

GRAPH_CLASSES = (
    ".onto-graph-wrap",
    ".onto-graph-toolbar",
    ".onto-graph-svg",
    ".onto-graph-node",
    ".onto-graph-box",
    ".onto-graph-label",
    ".onto-graph-count",
    ".onto-graph-edge",
    ".onto-graph-edge-label",
    ".onto-graph-cardinality",
    ".is-selected",
    ".is-dim",
)


def graph_function(name, stop):
    """The source of one graph function, up to the next named function."""
    body = ONTOLOGY.split(f"function {name}", 1)[1]
    return body.split(f"function {stop}", 1)[0]


def test_graph_tab_is_first_and_the_default():
    assert "let ontoTab = 'graph';" in ONTOLOGY
    tabs = re.search(r"const tabs = \[(.*?)\];", ONTOLOGY, re.S)
    assert tabs is not None
    assert re.findall(r"\['([a-z]+)'", tabs.group(1)) == [
        "graph",
        "types",
        "instances",
        "runs",
    ]


def test_graph_reuses_the_existing_types_endpoint():
    graph_load = ONTOLOGY.split("function ontoLoadGraph", 1)[1]
    graph_load = graph_load.split("function ontoGraphModel", 1)[0]
    assert "API.get('/api/ontology/types')" in graph_load
    assert "function ontoGraphModel(types)" in ONTOLOGY
    assert "function ontoRenderGraph()" in ONTOLOGY
    assert "function ontoGraphComputeLayout(model)" in ONTOLOGY


def test_link_types_become_one_directed_edge_each():
    model = ONTOLOGY.split("function ontoGraphModel", 1)[1]
    model = model.split("function ontoGraphShortLabel", 1)[0]
    assert "seen[apiName]" in model
    assert "entry.direction === 'out'" in model
    assert "from: out ? type.api_name : entry.other" in model
    assert "to: out ? entry.other : type.api_name" in model


def test_layout_is_deterministic_and_has_no_animation_loop():
    assert "Math.random" not in ONTOLOGY
    assert "requestAnimationFrame" not in ONTOLOGY
    assert re.search(r"const ONTO_GRAPH_ITERATIONS = \d+;", ONTOLOGY)
    layout = ONTOLOGY.split("function ontoGraphComputeLayout", 1)[1]
    assert "Math.sqrt(5)" in layout  # golden-angle seed, not a random one


def test_graph_is_inline_svg_with_edges_before_nodes_and_arrow_markers():
    inner = ONTOLOGY.split("function ontoGraphSvgInner", 1)[1]
    inner = inner.split("function ontoGraphPaintSvg", 1)[0]
    assert 'viewBox="0 0 1200 800"' in ONTOLOGY
    assert 'preserveAspectRatio="xMidYMid meet"' in ONTOLOGY
    assert 'marker-end="url(#onto-graph-arrow)"' in ONTOLOGY
    assert "edgeMarkup + nodeMarkup" in inner
    assert "foreignObject" not in ONTOLOGY
    assert "<title>" in ONTOLOGY


def test_graph_nodes_open_type_detail_and_selection_dims_outsiders():
    assert "ontoGraphChoose" in ONTOLOGY
    assert "ontoShowType(apiName)" in ONTOLOGY
    assert "is-selected" in ONTOLOGY
    assert "is-dim" in ONTOLOGY
    assert 'id="onto-type-detail"' in ONTOLOGY


def test_graph_escape_defers_to_the_maximized_chat():
    escape = ONTOLOGY.rsplit("addEventListener('keydown'", 1)[1]
    assert "classList.contains('dock-max')" in escape
    assert "ontoGraphSelected = null" in escape
    assert "ontoCloseDetail()" in escape


def test_empty_graph_guides_the_user_to_chat():
    assert "No object types yet" in ONTOLOGY
    assert "ask in the chat" in ONTOLOGY


def test_graph_styles_use_tokens_and_keep_a_fixed_height():
    for selector in GRAPH_CLASSES:
        assert selector in CSS, selector
    svg = CSS.split(".onto-graph-svg {", 1)[1].split("}", 1)[0]
    assert "height: min(62vh, 640px)" in svg
    assert "touch-action: none" in svg
    assert ".onto-graph-node:focus-visible" in CSS
    assert "var(--byo-accent" in CSS.split(".onto-graph-node:focus-visible", 1)[1][:160]


def test_graph_adds_no_external_resources():
    for text in (ONTOLOGY, INDEX, CSS):
        assert "@import" not in text
        assert not re.search(r"https?://(?!www\.w3\.org)", text)


def test_graph_adds_no_animation_loop():
    for text in (CSS, ONTOLOGY):
        assert "@keyframes" not in text
        assert "infinite" not in text


def test_pointer_up_tap_chooses_the_node_and_suppresses_the_trailing_click():
    up = graph_function("ontoGraphPointerUp", "ontoGraphClick")
    assert "drag.mode === 'node' && !drag.moved" in up
    assert "ontoGraphChoose(drag.node.id)" in up
    assert "ontoGraphSuppressClick = true" in up
    assert "window.setTimeout(function () { ontoGraphSuppressClick = false; }, 0)" in up
    assert "ontoGraphSuppressClick = drag.moved" in up


def test_pointer_click_stays_only_as_the_synthetic_fallback():
    click = graph_function("ontoGraphClick", "ontoGraphKeyDown")
    assert "ontoGraphSuppressClick" in click
    assert "event.target.closest" in click
    assert "ontoGraphChoose(node.getAttribute('data-node'))" in click


def test_cardinality_codes_map_the_four_values_and_echo_unknown_ones():
    fn = graph_function("ontoGraphCardinalityCode", "ontoGraphComputeLayout")
    for enum, code in (
        ("one_to_one", "1 : 1"),
        ("one_to_many", "1 : N"),
        ("many_to_one", "N : 1"),
        ("many_to_many", "N : N"),
    ):
        assert f"{enum}: '{code}'" in fn
    assert "hasOwnProperty.call(codes, key) ? codes[key] : key" in fn


def test_every_edge_carries_the_backend_cardinality_without_a_guess():
    model = graph_function("ontoGraphModel", "ontoGraphShortLabel")
    assert "cardinality: entry.cardinality || ''" in model
    assert "many_to_many" not in model


def test_edge_label_has_a_second_cardinality_line_and_a_full_title():
    edge = graph_function("ontoGraphEdgeHtml", "ontoGraphNodeHtml")
    assert "ontoGraphCardinalityCode(cardinality)" in edge
    assert 'class="onto-graph-cardinality"' in edge
    assert "labelY + 13" in edge
    assert "<title>" in edge
    assert "' (' + code + ')'" in edge
    assert "esc(code)" in edge


def test_graph_legend_and_type_detail_table_show_cardinality():
    assert "Node = object type · arrow = link type " in ONTOLOGY
    assert "(1 : N)" in ONTOLOGY
    detail = graph_function("ontoRenderTypeDetail", "ontoTypeObjectPage")
    assert "<th>Cardinality</th>" in detail
    assert "ontoGraphCardinalityCode(cardinality)" in detail
    assert "'—'" in detail


def test_cardinality_style_is_a_token_only_middle_anchored_line():
    assert ".onto-graph-cardinality {" in CSS
    rule = CSS.split(".onto-graph-cardinality {", 1)[1].split("}", 1)[0]
    assert "var(--byo-text-3)" in rule
    assert "var(--byo-font-mono)" in rule
    assert "var(--byo-ink-soft)" in rule
    assert "text-anchor: middle" in rule
    assert "pointer-events: none" in rule
