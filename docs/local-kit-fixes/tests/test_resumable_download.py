"""Transport-only regressions with fake task folders; no benchmark content."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import httpx

spec=importlib.util.spec_from_file_location('ple_download_fixture',Path(__file__).resolve().parents[1]/'eval/run.py')
run=importlib.util.module_from_spec(spec);sys.modules[spec.name]=run;spec.loader.exec_module(run)


class DownloadTests(unittest.TestCase):
  def test_completed_tasks_checkpoint_and_partial_files_survive_retry(self):
    with tempfile.TemporaryDirectory() as folder:
      root=Path(folder);revision='a'*40
      cache=root/run.TASKS_CACHE/revision
      partial=cache/'tasks/fixture-a/partial.bin'
      partial.parent.mkdir(parents=True);partial.write_bytes(b'original partial')
      calls=[];first=True
      def download(repo,rev,ids,dest,token):
        nonlocal first
        self.assertEqual((repo,rev,dest),('fixture/repo',revision,cache))
        self.assertEqual(len(ids),1);calls.extend(ids)
        task=ids[0];target=dest/'tasks'/task;target.mkdir(parents=True,exist_ok=True)
        if task=='fixture-a':self.assertEqual(partial.read_bytes(),b'original partial')
        if task=='fixture-b' and first:
          first=False;(target/'partial.bin').write_bytes(b'keep me')
          raise run.HubUnreachable('synthetic interrupted download')
        if task=='fixture-b':self.assertEqual((target/'partial.bin').read_bytes(),b'keep me')
        (target/'task.toml').write_text('synthetic fixture')
      with patch.object(run.stack,'cache_root',return_value=root), patch.object(run,'dataset_repo',return_value='fixture/repo'), patch.object(run,'latest_revision',return_value=revision), patch.object(run,'download_tasks',side_effect=download):
        with self.assertRaises(run.HubUnreachable):run.resolve_tasks(['fixture-a','fixture-b'],None,{})
        self.assertTrue(run._finished(cache,'fixture-a').is_file())
        self.assertFalse(run._finished(cache,'fixture-b').exists())
        found=run.resolve_tasks(['fixture-a','fixture-b'],None,{})
      self.assertEqual(calls,['fixture-a','fixture-b','fixture-b'])
      self.assertTrue(all(run._usable(cache,t) for t in found))

  def test_symlink_download_is_rejected_without_completion_marker(self):
    with tempfile.TemporaryDirectory() as folder:
      root=Path(folder);revision='b'*40;cache=root/run.TASKS_CACHE/revision
      def download(repo,rev,ids,dest,token):
        target=dest/'tasks'/ids[0];target.mkdir(parents=True)
        (target/'task.toml').write_text('synthetic fixture')
        (target/'link').symlink_to(target/'task.toml')
      with patch.object(run.stack,'cache_root',return_value=root), patch.object(run,'dataset_repo',return_value='fixture/repo'), patch.object(run,'latest_revision',return_value=revision), patch.object(run,'download_tasks',side_effect=download):
        with self.assertRaises(run.TasksError):run.resolve_tasks(['fixture-a'],None,{})
      self.assertFalse(run._finished(cache,'fixture-a').exists())

  def test_transport_retry_retains_pin_and_hub_rate_limit_handling(self):
    with patch('huggingface_hub.snapshot_download',side_effect=[httpx.RemoteProtocolError('synthetic disconnect'),None]) as download, patch.object(run.time,'sleep') as sleep:
      run.download_tasks('fixture/repo','c'*40,['fixture-a'],Path('/synthetic/cache'),'fixture-token')
    self.assertEqual(download.call_count,2)
    self.assertEqual(download.call_args_list[0],download.call_args_list[1])
    self.assertEqual(download.call_args.kwargs['max_workers'],2)
    self.assertEqual(download.call_args.kwargs['allow_patterns'],['tasks/fixture-a/**'])
    sleep.assert_called_once_with(15)

  def test_non_transient_failure_is_not_retried(self):
    request=httpx.Request('GET','https://example.invalid/fixture')
    error=httpx.HTTPStatusError('synthetic denied',request=request,response=httpx.Response(403,request=request))
    with patch('huggingface_hub.snapshot_download',side_effect=error) as download, patch.object(run.time,'sleep') as sleep:
      with self.assertRaises(run.TasksError):run.download_tasks('fixture/repo','d'*40,['fixture-a'],Path('/synthetic/cache'),'fixture-token')
    self.assertEqual(download.call_count,1);sleep.assert_not_called()


if __name__=='__main__':unittest.main()
