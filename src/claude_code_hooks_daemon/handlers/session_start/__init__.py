"""SessionStart event handlers."""

from . import secret_file_hygiene_checker as _secret_file_hygiene_checker_module
from .autonomy_notice import AutonomyNoticeHandler
from .branch_sweep import BranchSweepHandler
from .ccy_supervisor_integrity import CcySupervisorIntegrityHandler
from .config_optimisation_reminder import ConfigOptimisationReminderHandler
from .contract_staleness import ContractStalenessHandler
from .coordinator_board import CoordinatorBoardHandler
from .coordinator_conduct import CoordinatorConductHandler
from .disclosure_reset_session_start import DisclosureResetSessionStartHandler
from .forge_settings_advisor import ForgeSettingsAdvisorHandler
from .git_filemode_checker import GitFilemodeCheckerHandler
from .git_upstream_checker import GitUpstreamCheckerHandler
from .gitignore_safety_checker import GitignoreSafetyCheckerHandler
from .hook_registration_checker import HookRegistrationCheckerHandler
from .lsp_noise_checker import LspNoiseCheckerHandler
from .model_fallback_detector import ModelFallbackDetectorHandler
from .optimal_config_checker import OptimalConfigCheckerHandler
from .persistent_cron_assertor import PersistentCronAssertorHandler
from .plan_qa_sweep import PlanQaSweepHandler
from .pre_push_hook_gap_checker import PrePushHookGapCheckerHandler
from .project_handler_load_checker import ProjectHandlerLoadCheckerHandler
from .relay_binary_checker import RelayBinaryCheckerHandler
from .remote_docs_staleness import RemoteDocsStalenessHandler
from .routine_qa_sweep import RoutineQaSweepHandler
from .skill_opportunity_detector import SkillOpportunityDetectorHandler
from .suggest_statusline import SuggestStatusLineHandler
from .tool_disable_advisor import ToolDisableAdvisorHandler
from .unproven_venv_advisor import UnprovenVenvAdvisorHandler
from .version_check import VersionCheckHandler
from .workflow_linter_advisor import WorkflowLinterAdvisorHandler

SecretFileHygieneCheckerHandler = (
    _secret_file_hygiene_checker_module.SecretFileHygieneCheckerHandler
)

__all__ = [
    "AutonomyNoticeHandler",
    "BranchSweepHandler",
    "CcySupervisorIntegrityHandler",
    "ConfigOptimisationReminderHandler",
    "ContractStalenessHandler",
    "CoordinatorBoardHandler",
    "CoordinatorConductHandler",
    "DisclosureResetSessionStartHandler",
    "ForgeSettingsAdvisorHandler",
    "GitFilemodeCheckerHandler",
    "GitUpstreamCheckerHandler",
    "GitignoreSafetyCheckerHandler",
    "HookRegistrationCheckerHandler",
    "LspNoiseCheckerHandler",
    "ModelFallbackDetectorHandler",
    "OptimalConfigCheckerHandler",
    "PersistentCronAssertorHandler",
    "PlanQaSweepHandler",
    "PrePushHookGapCheckerHandler",
    "ProjectHandlerLoadCheckerHandler",
    "RelayBinaryCheckerHandler",
    "RemoteDocsStalenessHandler",
    "RoutineQaSweepHandler",
    "SecretFileHygieneCheckerHandler",
    "SkillOpportunityDetectorHandler",
    "SuggestStatusLineHandler",
    "ToolDisableAdvisorHandler",
    "UnprovenVenvAdvisorHandler",
    "VersionCheckHandler",
    "WorkflowLinterAdvisorHandler",
]
