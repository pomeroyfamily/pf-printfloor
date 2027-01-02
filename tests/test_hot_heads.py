"""A parked toolhead can be hot while the one in use is cold: cutting power then can clog it (code review 2027-01-01)."""
import pytest

from app.autocycle import blocked_by
from app.models import ConnState, JobState, PrinterStatus, Temperature
from app.plugs import needs_confirmation


@pytest.mark.parametrize("hot,held", [(180, True), (30, False)])
def test_a_hot_parked_head_holds_off_the_power(hot, held):
    st = PrinterStatus(printer_id="u1", connection=ConnState.ONLINE, state=JobState.FINISHED, temps=[
        Temperature(key="nozzle", label="Nozzle", current=28), Temperature(key="tool0", label="T1 nozzle", current=28),
        Temperature(key="tool2", label="T3 nozzle", current=hot)])
    assert (blocked_by(st) == "nozzle still hot") is held
    assert bool(needs_confirmation(st)) is held
