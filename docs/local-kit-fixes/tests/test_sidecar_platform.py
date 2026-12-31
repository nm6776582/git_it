"""Regression check for Harbor's native-ARM sidecar versus amd64 Compose."""
import logging
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from kit.harbor_docker import KitDockerEnvironment
from kit.stack import PLATFORM


class SidecarPlatformTests(unittest.IsolatedAsyncioTestCase):
  async def test_sidecar_uses_evaluator_platform_and_preserves_build_context(self):
    environment = object.__new__(KitDockerEnvironment)
    environment._env_vars = SimpleNamespace()
    environment.logger = logging.getLogger("sidecar-platform-test")
    image = "harbor-prebuilt:test-amd64"
    with patch("kit.harbor_docker.ensure_docker_image_built", new_callable=AsyncMock,
               return_value=image) as build:
      await environment._ensure_egress_control_sidecar_image_built()
    self.assertEqual(PLATFORM, "linux/amd64")
    self.assertEqual(build.await_args.kwargs["platform"], PLATFORM)
    self.assertEqual(build.await_args.kwargs["docker_build_context"],
                     environment._EGRESS_CONTROL_SIDECAR_CONTEXT_PATH)
    self.assertEqual(build.await_args.kwargs["dockerfile_path"],
                     environment._egress_control_sidecar_dockerfile_path())
    self.assertEqual(environment._env_vars.egress_control_sidecar_image_name, image)


if __name__ == "__main__":
  unittest.main()
