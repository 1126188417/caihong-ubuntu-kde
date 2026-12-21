import unittest


def compute_lu_queue_depth(
    lu_bqueuedepth: int,
    dev_bqueuedepth: int,
    hba_nutrs: int,
    reserved_slots: int = 1,
    is_well_known_lu: bool = False,
) -> int:
    max_controller = max(1, hba_nutrs - reserved_slots)
    if is_well_known_lu:
        return 1
    if lu_bqueuedepth > 0:
        return min(lu_bqueuedepth, max_controller)
    if dev_bqueuedepth <= 1:
        return 1
    shared_usable = max(1, dev_bqueuedepth - reserved_slots)
    return min(shared_usable, max_controller)


class TestUfsQueueDepth(unittest.TestCase):
    def test_caihong_shared_queue_32_on_64_slot_controller(self):
        self.assertEqual(compute_lu_queue_depth(0, 32, 64, reserved_slots=1), 31)

    def test_nonzero_lu_queue_depth_preserved(self):
        self.assertEqual(compute_lu_queue_depth(16, 32, 64, reserved_slots=1), 16)
        self.assertEqual(compute_lu_queue_depth(48, 32, 64, reserved_slots=1), 48)

    def test_global_depth_zero_or_one(self):
        self.assertEqual(compute_lu_queue_depth(0, 0, 64, reserved_slots=1), 1)
        self.assertEqual(compute_lu_queue_depth(0, 1, 64, reserved_slots=1), 1)

    def test_controller_smaller_than_device(self):
        self.assertEqual(compute_lu_queue_depth(0, 64, 32, reserved_slots=1), 31)
        self.assertEqual(compute_lu_queue_depth(0, 64, 16, reserved_slots=1), 15)

    def test_special_well_known_lu(self):
        self.assertEqual(compute_lu_queue_depth(0, 32, 64, reserved_slots=1, is_well_known_lu=True), 1)

    def test_not_hardcoded_31(self):
        self.assertEqual(compute_lu_queue_depth(0, 64, 128, reserved_slots=1), 63)


if __name__ == "__main__":
    unittest.main()
