from backend.canvas_edit.recompose import recompose_layout


def test_user_placed_tiles_stay_put() -> None:
    layout = [
        {
            "i": "kpi",
            "x": 0,
            "y": 0,
            "w": 3,
            "h": 6,
            "widget_type": "single_number",
            "user_placed": False,
        },
        {
            "i": "sticky",
            "x": 6,
            "y": 20,
            "w": 6,
            "h": 8,
            "widget_type": "time_trend",
            "user_placed": True,
        },
        {
            "i": "table",
            "x": 0,
            "y": 6,
            "w": 12,
            "h": 14,
            "widget_type": "tabular",
            "user_placed": False,
        },
    ]
    next_layout = recompose_layout(layout)
    sticky = next(item for item in next_layout if item["i"] == "sticky")
    assert sticky["x"] == 6
    assert sticky["y"] == 20
    assert sticky["w"] == 6
    assert sticky["h"] == 8
    fluid = [item for item in next_layout if item["i"] != "sticky"]
    assert all(item["user_placed"] is False for item in fluid)
    assert all(isinstance(item["y"], int) and item["y"] >= 28 for item in fluid)


def test_kpis_share_a_row() -> None:
    layout = [
        {
            "i": f"k{index}",
            "x": 0,
            "y": index * 6,
            "w": 12,
            "h": 6,
            "widget_type": "single_number",
            "user_placed": False,
        }
        for index in range(4)
    ]
    next_layout = recompose_layout(layout)
    ys = {item["y"] for item in next_layout}
    assert ys == {0}
    xs = sorted(item["x"] for item in next_layout if isinstance(item["x"], int))
    assert xs == [0, 3, 6, 9]
