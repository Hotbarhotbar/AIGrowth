# -*- coding: utf-8 -*-
"""System A · run_pipeline.py wrapper 测试。

S1：搜索步骤失败（subprocess 非零退出）时，生成步骤（generate_topics.py）绝不被调用。
run_pipeline.py 用 subprocess(check=True) 两步调用；搜索失败触发 CalledProcessError
→ sys.exit(子进程码)，生成步骤不会执行。
"""
import subprocess
import sys
import unittest
from unittest import mock

import scripts.run_pipeline as rp


_ARGV = ["run_pipeline.py", "evening"]


class TestPipelineWrapperSearchFailure(unittest.TestCase):
    def test_search_failure_blocks_generation(self):
        gen_called = {"v": False}

        def fake_run(cmd, check=False, **kw):
            joined = " ".join(str(c) for c in cmd)
            if "hot_topic_search.py" in joined:
                # 搜索步骤失败：非零退出
                raise subprocess.CalledProcessError(1, cmd)
            if "generate_topics.py" in joined:
                gen_called["v"] = True  # 不应到达此处
            return subprocess.CompletedProcess(cmd, 0)

        with mock.patch.object(subprocess, "run", fake_run):
            with mock.patch.object(sys, "argv", _ARGV):
                with self.assertRaises(SystemExit) as ctx:
                    rp.main()
        self.assertEqual(ctx.exception.code, 1, "应原样传播搜索步骤退出码")
        self.assertFalse(gen_called["v"], "搜索失败后不得继续调用 generate_topics.py")

    def test_search_ok_then_generate_called(self):
        called = {"search": False, "gen": False}

        def fake_run(cmd, check=False, **kw):
            joined = " ".join(str(c) for c in cmd)
            if "hot_topic_search.py" in joined:
                called["search"] = True
            elif "generate_topics.py" in joined:
                called["gen"] = True
            return subprocess.CompletedProcess(cmd, 0)

        with mock.patch.object(subprocess, "run", fake_run):
            with mock.patch.object(sys, "argv", _ARGV):
                rp.main()
        self.assertTrue(called["search"], "搜索步骤应被调用")
        self.assertTrue(called["gen"], "搜索成功后应继续执行生成步骤")


if __name__ == "__main__":
    unittest.main()
