"""The Healthchecks checks as infra/terraform/healthchecks/main.tf declares them in local.checks, through the one reader of that file,
check_result.healthchecks_checks, which pgdt_verify's task dag_states also reads; the names the tests import stay here."""

from dt.publish.check_result import HEALTHCHECKS_TF as MAIN_TF
from dt.publish.check_result import ROOT
from dt.publish.check_result import healthchecks_checks as checks

TF_DIR = MAIN_TF.parent

__all__ = ["MAIN_TF", "ROOT", "TF_DIR", "checks"]
