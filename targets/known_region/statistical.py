from contracts.metric_spec import binary
from contracts.statistical_region import PassthroughStatisticalRegionPolicy
from targets.statistical import StatisticalTargetProfile

STATISTICAL_TARGET_PROFILE = StatisticalTargetProfile(
    target="known_region", binary_metric="c_event", dkw_metric="c_event",
    metric_specs={"c_event": binary()},
)


def build_statistical_region_policy(*, case_kind, config_module_name=None):
    return PassthroughStatisticalRegionPolicy()
