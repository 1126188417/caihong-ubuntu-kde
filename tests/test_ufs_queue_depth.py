"""Unit tests faithfully modeling Osilvfe/linux@a8e20e37 (drivers/ufs/core/ufshcd.c).

Distinguishes:
1) `ufshcd_lu_init_queue_depth_arg`: the exact `lun_qdepth` integer computed in
   `ufshcd_lu_init()` and passed to `scsi_change_queue_depth(sdev, lun_qdepth)`.
2) `scsi_midlayer_effective_queue_depth`: the effective `sdev->queue_depth` after
   SCSI midlayer clamps to `[1, shost->can_queue]` (where `shost->can_queue` is
   normally `hba->nutrs - UFSHCD_NUM_RESERVED`).

Source reference (Osilvfe/linux@a8e20e37232839e8f8183c3b489cf58c86fb69d1):
    int lun_qdepth = 0;
    if (!ufshcd_read_unit_desc_param(...)) {
        lun_qdepth = param_read_buf;
    } else if (ufs_is_wlun(sdev->lun)) {
        lun_qdepth = 1;
    }
    if (!lun_qdepth) {
        if (hba->dev_info.bqueuedepth) {
            lun_qdepth = max_t(int, 1,
                min_t(int, hba->dev_info.bqueuedepth, hba->nutrs) - UFSHCD_NUM_RESERVED);
        } else {
            lun_qdepth = hba->nutrs;
        }
    }
    scsi_change_queue_depth(sdev, lun_qdepth);
"""
import unittest

UFSHCD_NUM_RESERVED = 1


def ufshcd_lu_init_queue_depth_arg(
    unit_desc_ok: bool,
    lu_qdepth_param: int,
    is_wlun: bool,
    bqueuedepth: int,
    nutrs: int,
    num_reserved: int = UFSHCD_NUM_RESERVED,
) -> int:
    """Exact C logic of ufshcd_lu_init() in Osilvfe/linux@a8e20e37."""
    lun_qdepth = 0
    if unit_desc_ok:
        lun_qdepth = lu_qdepth_param
    elif is_wlun:
        lun_qdepth = 1

    if lun_qdepth == 0:
        if bqueuedepth:
            lun_qdepth = max(1, min(bqueuedepth, nutrs) - num_reserved)
        else:
            lun_qdepth = nutrs

    return lun_qdepth


def scsi_midlayer_effective_queue_depth(lun_qdepth_arg: int, shost_can_queue: int) -> int:
    """SCSI midlayer clamp: scsi_change_queue_depth clamps to [1, shost->can_queue]."""
    if lun_qdepth_arg <= 0:
        return 1
    return min(lun_qdepth_arg, max(1, shost_can_queue))


class TestUfsQueueDepthA8e20e37(unittest.TestCase):
    def test_bqueuedepth_zero_passes_nutrs_then_clamped_by_scsi_midlayer(self):
        # Critical fix vs Round 1: when bqueuedepth == 0, C code sets lun_qdepth = hba->nutrs (NOT 1).
        arg = ufshcd_lu_init_queue_depth_arg(
            unit_desc_ok=True, lu_qdepth_param=0, is_wlun=False, bqueuedepth=0, nutrs=32
        )
        self.assertEqual(arg, 32)
        # SCSI midlayer clamps against shost->can_queue (typically nutrs - UFSHCD_NUM_RESERVED = 31)
        self.assertEqual(scsi_midlayer_effective_queue_depth(arg, shost_can_queue=31), 31)

    def test_caihong_normal_lu_shared_queue_nutrs_32_bqueuedepth_64(self):
        arg = ufshcd_lu_init_queue_depth_arg(
            unit_desc_ok=True, lu_qdepth_param=0, is_wlun=False, bqueuedepth=64, nutrs=32
        )
        self.assertEqual(arg, 31)
        self.assertEqual(scsi_midlayer_effective_queue_depth(arg, shost_can_queue=31), 31)

    def test_wlun_without_unit_descriptor_uses_1(self):
        arg = ufshcd_lu_init_queue_depth_arg(
            unit_desc_ok=False, lu_qdepth_param=0, is_wlun=True, bqueuedepth=64, nutrs=32
        )
        self.assertEqual(arg, 1)

    def test_explicit_nonzero_lu_qdepth_preserved(self):
        arg = ufshcd_lu_init_queue_depth_arg(
            unit_desc_ok=True, lu_qdepth_param=16, is_wlun=False, bqueuedepth=64, nutrs=32
        )
        self.assertEqual(arg, 16)

    def test_bqueuedepth_1_clamps_to_at_least_1(self):
        arg = ufshcd_lu_init_queue_depth_arg(
            unit_desc_ok=True, lu_qdepth_param=0, is_wlun=False, bqueuedepth=1, nutrs=32
        )
        self.assertEqual(arg, 1)

    def test_bqueuedepth_smaller_than_nutrs_reserves_1(self):
        arg = ufshcd_lu_init_queue_depth_arg(
            unit_desc_ok=True, lu_qdepth_param=0, is_wlun=False, bqueuedepth=16, nutrs=32
        )
        self.assertEqual(arg, 15)


if __name__ == "__main__":
    unittest.main()
