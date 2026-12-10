import simulations


def setup_function():
    simulations.clear()


def test_each_simulation_gets_its_own_slot():
    a = simulations.create({"s": 1}, {"r": 1}, "x")
    b = simulations.create({"s": 2}, {"r": 2}, "y")
    assert a != b
    assert simulations.get(a)["signed"] == {"s": 1}
    assert simulations.latest()["id"] == b


def test_store_is_bounded():
    ids = [simulations.create({}, {}, "x") for _ in range(simulations.MAX_SIMULATIONS + 5)]
    assert simulations.get(ids[0]) is None
    assert simulations.get(ids[-1]) is not None


def test_approve_states():
    sim_id = simulations.create({}, {}, "x")
    assert simulations.approve("missing", "a") == "unknown"
    assert simulations.approve(sim_id, "a") == "ok"
    assert simulations.approve(sim_id, "b") == "already_approved"
    assert simulations.get(sim_id)["approved_by"] == "a"
