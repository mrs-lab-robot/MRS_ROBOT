from server.feedback import JointFeedback


def test_joint_source_stamps_are_independent_and_not_synthesized():
    feedback = JointFeedback()
    feedback.available = True
    t = 1796886000000000
    feedback.update({"arm": 1.0}, t)
    feedback.update({"head": 0.5}, t + 10000)
    data = feedback.snapshot()["data"]
    assert data["joint_stamp_us"] == {"arm": t, "head": t + 10000}
    feedback.update({"arm": 2.0})  # legacy source has no acquisition stamp
    assert feedback.snapshot()["data"]["joint_stamp_us"] == {"head": t + 10000}
    feedback.update({"head": 0.8}, 1234567)  # not ROS system-clock epoch
    assert feedback.snapshot()["data"]["joint_stamp_us"] == {}


def test_stale_joint_stamp_is_not_published():
    feedback = JointFeedback(stale_after=-1)
    feedback.update({"arm": 1.0}, 1796886000000000)
    assert feedback.snapshot()["data"]["joint_stamp_us"] == {}
