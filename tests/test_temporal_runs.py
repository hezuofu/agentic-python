import pytest

pytest.importorskip("temporalio")

from temporalio.testing import ActivityEnvironment

from agentic.temporal import (
    TemporalAgentWorkflow,
    TemporalRunActivities,
)
from agentic.temporal.workflow import SegmentInput


async def test_activity_rejects_revision_before_creating_runtime():
    from temporalio.exceptions import ApplicationError

    def factory(name):
        raise AssertionError("wrong-revision request reached the factory")

    activities = TemporalRunActivities(factory, revision="v2")
    with pytest.raises(ApplicationError, match="revision does not match"):
        await ActivityEnvironment().run(activities.run_segment, SegmentInput("a", "v1", "task"))


async def test_worker_sandbox_can_load_workflow():
    from temporalio.workflow import _Definition

    from agentic.temporal import _workflow_runner

    _workflow_runner().prepare_workflow(_Definition.must_from_class(TemporalAgentWorkflow))
