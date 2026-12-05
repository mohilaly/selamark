"""A finished render describes the form as it was. Any edit to the roster, the source or the
settings returns the run to Ready: the bar, the rows, Reveal Copies and the run's message all follow.
Only what the window shows is tested here, so the source and the render are fakes (conftest)."""
from conftest import wait_idle

from selamark_app.model import Phase, RowStatus


def render_done(qtbot, m, job: str) -> None:
    m.job_name.setText(job)
    assert m.render(), m.rows_msg.text.text()
    wait_idle(qtbot, m)
    assert m.driver.run.phase is Phase.DONE, m.rows_msg.text.text()
    assert m.bar.stage.text().endswith("made") and m.reveal_btn.isVisible()
    assert "ready in" in m.rows_msg.text.text() and not m.rows_msg.isHidden()


def assert_ready(m, n: int) -> None:
    assert m.driver.run.phase is Phase.IDLE
    assert m.bar.stage.text().startswith(f"Ready to make {n} "), m.bar.stage.text()
    assert not m.reveal_btn.isVisible()
    assert [r.status for r in m.rows] == [RowStatus.READY] * n
    assert m.rows_msg.isHidden(), f"the last run's message stays: {m.rows_msg.text.text()}"


def test_edits_after_a_render_return_the_run_to_ready(qtbot, window, fake_source, fake_render):
    w = window()
    m = w.mark
    clip = fake_source()
    assert m.load_source(clip)
    m.add_names(["Name One"])

    render_done(qtbot, m, "edit_a")
    m.rename_row(0, "Name Uno")
    assert_ready(m, 1)

    render_done(qtbot, m, "edit_b")
    m.add_names(["Name Two"])
    assert_ready(m, 2)

    render_done(qtbot, m, "edit_c")
    m.footer.setText("Copy for {name}")
    assert_ready(m, 2)

    render_done(qtbot, m, "edit_d")
    m.crf.setValue(m.crf.value() + 1)
    assert_ready(m, 2)

    render_done(qtbot, m, "edit_e")
    assert m.load_source(clip)
    assert_ready(m, 2)


def test_an_edit_after_a_failed_render_clears_its_message_and_keeps_a_new_one(qtbot, window, fake_source,
                                                                              fake_render):
    w = window()
    m = w.mark
    assert m.load_source(fake_source("black.mp4"))
    m.add_names(["Name One"])
    m.job_name.setText("edit_fail")
    assert m.render()
    wait_idle(qtbot, m)
    assert m.driver.run.phase is Phase.FAILED and not m.rows_msg.isHidden()
    m.crf.setValue(m.crf.value() + 1)
    assert_ready(m, 1)

    assert m.load_source(fake_source())
    render_done(qtbot, m, "edit_f")
    m.add_names(["Name One", "Name Two"])
    assert m.driver.run.phase is Phase.IDLE and [r.name for r in m.rows] == ["Name One", "Name Two"]
    assert "already in the list" in m.rows_msg.text.text() and not m.rows_msg.isHidden(),         "a roster edit's own warning survives the run going back to Ready"
