"""Synthetic build-transport fixtures; no benchmark inputs or graders are read."""
import importlib.util
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import call,patch

spec=importlib.util.spec_from_file_location('ple_image_retry_fixture',Path(__file__).resolve().parents[1]/'eval/run.py')
run=importlib.util.module_from_spec(spec);sys.modules[spec.name]=run;spec.loader.exec_module(run)


class ImageRetryTests(unittest.TestCase):
    task=Path('/synthetic/fixture-task')
    context=Path('/synthetic/fixture-task/environment')
    tag='synthetic-fixture:unchanged'

    def exercise(self,results):
        with patch.object(run.subprocess,'run',side_effect=results) as execute, \
             patch.object(run,'task_toml',return_value={'environment':{'build_timeout_sec':90}}), \
             patch.object(run.time,'sleep') as sleep:
            value=run._built(self.task,self.context,self.tag)
        return value,execute,sleep

    def test_cached_image_is_reused_without_a_build(self):
        value,execute,sleep=self.exercise([SimpleNamespace(returncode=0,stdout=run.stack.PLATFORM+'\n')])
        self.assertEqual(value,self.tag)
        self.assertEqual(execute.call_count,1)
        self.assertEqual(execute.call_args.args[0],['docker','image','inspect','--format','{{.Os}}/{{.Architecture}}',self.tag])
        sleep.assert_not_called()

    def test_native_arm_cache_is_rebuilt_for_the_evaluator_platform(self):
        value,execute,sleep=self.exercise([SimpleNamespace(returncode=0,stdout='linux/arm64\n'),SimpleNamespace(returncode=0)])
        self.assertEqual(value,self.tag)
        command=execute.call_args.args[0]
        self.assertEqual(command[command.index('--platform')+1],run.stack.PLATFORM)
        self.assertEqual(execute.call_args.kwargs['env']['DOCKER_DEFAULT_PLATFORM'],run.stack.PLATFORM)
        sleep.assert_not_called()

    def test_tls_failure_retries_identical_context_and_time_limit(self):
        failed=SimpleNamespace(returncode=1,stderr='error decoding response body: peer closed connection without sending TLS close_notify',stdout='')
        value,execute,sleep=self.exercise([SimpleNamespace(returncode=1),failed,SimpleNamespace(returncode=0)])
        self.assertEqual(value,self.tag)
        self.assertEqual(execute.call_args_list[1],execute.call_args_list[2])
        self.assertEqual(execute.call_args.kwargs['timeout'],run.LOCAL_BUILD_SEC)
        sleep.assert_called_once_with(15)

    def test_build_timeout_retries_without_extending_per_attempt_limit(self):
        value,execute,sleep=self.exercise([SimpleNamespace(returncode=1),subprocess.TimeoutExpired('synthetic build',3600),SimpleNamespace(returncode=0)])
        self.assertEqual(value,self.tag)
        self.assertEqual(execute.call_args_list[1],execute.call_args_list[2])
        sleep.assert_called_once_with(15)

    def test_persistent_transport_failure_stops_after_three_builds(self):
        failure=SimpleNamespace(returncode=1,stderr='error decoding response body',stdout='')
        with patch.object(run.subprocess,'run',side_effect=[SimpleNamespace(returncode=1),failure,failure,failure]) as execute, patch.object(run,'task_toml',return_value={}), patch.object(run.time,'sleep') as sleep:
            with self.assertRaises(run.ImageNotBuilt):run._built(self.task,self.context,self.tag)
        self.assertEqual(execute.call_count,4)
        self.assertEqual(sleep.call_args_list,[call(15),call(30)])

    def test_deterministic_build_and_auth_failures_are_not_retried(self):
        for message in ['401 Unauthorized','403 Forbidden with error decoding response body','Dockerfile parse error on line 2','No matching distribution found for nonexistent-fixture','404 Not Found']:
            with self.subTest(message=message):
                failure=SimpleNamespace(returncode=1,stderr=message,stdout='')
                with patch.object(run.subprocess,'run',side_effect=[SimpleNamespace(returncode=1),failure]) as execute, patch.object(run,'task_toml',return_value={}), patch.object(run.time,'sleep') as sleep:
                    with self.assertRaises(run.ImageNotBuilt):run._built(self.task,self.context,self.tag)
                self.assertEqual(execute.call_count,2);sleep.assert_not_called()

    def test_timeout_retry_is_bounded(self):
        with patch.object(run.subprocess,'run',side_effect=[SimpleNamespace(returncode=1),*[subprocess.TimeoutExpired('synthetic build',3600)]*3]) as execute, patch.object(run,'task_toml',return_value={}), patch.object(run.time,'sleep') as sleep:
            with self.assertRaisesRegex(run.ImageNotBuilt,'3600'):run._built(self.task,self.context,self.tag)
        self.assertEqual(execute.call_count,4)
        self.assertEqual(sleep.call_args_list,[call(15),call(30)])


if __name__=='__main__':unittest.main()
