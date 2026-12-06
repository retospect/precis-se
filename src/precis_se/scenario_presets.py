"""The scenario library seeded by precis-mcp migration 0162."""

from precis.design.scenarios import Scenario, ServiceEnvironment

SCENARIO_PRESETS = (
    Scenario(
        scenario_id="prototype",
        name="Prototype",
        quantity=1,
        objective_weights={"lead_time": 0.6, "cost": 0.3, "mass": 0.1},
        status="core",
        description="One-off. Getting it in hand beats getting it light or cheap; the "
        "lifetime families are off.",
        service_environment=ServiceEnvironment(
            env_id="bench_week",
            name="Bench, one week",
            lifetime_checks=False,
            expected_lifetime_s=604800.0,
            temp_min_k=288.0,
            temp_max_k=303.0,
            cycle_count=1000,
            duty_cycle=0.05,
            status="core",
            description="A prototype that lives on a bench for a week. lifetime_checks FALSE "
            "drops corrosion, creep and fatigue entirely — they are not what kills "
            "this design.",
        ),
    ),
    Scenario(
        scenario_id="small_batch",
        name="Small batch",
        quantity=100,
        objective_weights={"cost": 0.4, "mass": 0.3, "lead_time": 0.3},
        status="core",
        description="Tens to hundreds. Per-unit cost starts to bite and the parts have to "
        "last; tooling still does not pay for itself.",
        service_environment=ServiceEnvironment(
            env_id="indoor_5yr",
            name="Indoor service, five years",
            expected_lifetime_s=157680000.0,
            temp_min_k=283.0,
            temp_max_k=313.0,
            cycle_count=100000,
            duty_cycle=0.2,
            status="core",
            description="Ordinary indoor service. Fatigue and creep matter; corrosion is mild.",
        ),
    ),
    Scenario(
        scenario_id="mass_production",
        name="Mass production",
        quantity=100000,
        objective_weights={"cost": 0.6, "mass": 0.3, "lead_time": 0.1},
        status="core",
        description="Tooling amortises, so unit cost dominates and lead time barely "
        "registers. Full lifetime physics.",
        service_environment=ServiceEnvironment(
            env_id="general_10yr",
            name="General service, ten years",
            expected_lifetime_s=315360000.0,
            temp_min_k=243.0,
            temp_max_k=333.0,
            cycle_count=1000000,
            duty_cycle=0.4,
            chemical_exposure=("salt", "uv"),
            status="core",
            description="Outdoor-capable general service: the lifetime families all run, and "
            "salt plus UV exposure are declared.",
        ),
    ),
)
