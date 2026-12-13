from fastapi import APIRouter, Body, HTTPException

from app.models.evidence import LogAnalysisResponse
from app.models.incident import HealthResponse
from app.models.investigation import (
    CorrelationResponse,
    Finding,
    InvestigationRequest,
    InvestigationResponse,
)
from app.services.card import render_incident_card
from app.services.correlation import correlate
from app.services.deterministic import DeterministicInvestigator
from app.services.investigation import InvestigationError, InvestigationService
from app.services.llm import LLMError
from app.services.report import render_incident_report
from app.tools.changes import ChangesError, commits_from_github
from app.tools.github_client import GitHubClientError, get_github_client
from app.tools.log_analyzer import LogAnalyzer

router = APIRouter()
log_analyzer = LogAnalyzer()


@router.get("/health", response_model=HealthResponse, tags=["system"])
def health() -> HealthResponse:
    return HealthResponse(status="ok", service="sre-incident-assistant")


@router.post("/api/v1/logs/analyze", response_model=LogAnalysisResponse, tags=["evidence"])
def analyze_logs(
    content: str = Body(..., media_type="text/plain"),
    filename: str = "incident.log",
) -> LogAnalysisResponse:
    analysis = log_analyzer.analyze(content, filename)
    return LogAnalysisResponse(
        format=analysis.format,
        total_entries=analysis.total_entries,
        level_counts=analysis.level_counts,
        error_entries=[
            {
                "timestamp": entry.timestamp,
                "level": entry.level,
                "message": entry.message,
                "raw": entry.raw,
            }
            for entry in analysis.error_entries
        ],
        representative_entries=[
            {
                "timestamp": entry.timestamp,
                "level": entry.level,
                "message": entry.message,
                "raw": entry.raw,
            }
            for entry in analysis.representative_entries
        ],
        warnings=analysis.warnings,
    )


@router.get("/api/v1/github/{owner}/{repo}/commits", tags=["evidence"])
def recent_commits(owner: str, repo: str, limit: int = 10):
    try:
        return {
            "repository": f"{owner}/{repo}",
            "commits": [
                commit.__dict__
                for commit in get_github_client().get_recent_commits(
                    f"{owner}/{repo}", limit=limit
                )
            ],
        }
    except GitHubClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/api/v1/github/{owner}/{repo}/commits/{commit_sha}", tags=["evidence"])
def commit_diff(owner: str, repo: str, commit_sha: str):
    try:
        diff = get_github_client().get_commit_diff(f"{owner}/{repo}", commit_sha)
        return diff.__dict__
    except GitHubClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post(
    "/api/v1/investigations",
    response_model=InvestigationResponse,
    tags=["investigation"],
)
def investigate(request: InvestigationRequest) -> InvestigationResponse:
    try:
        result = InvestigationService().investigate(request)
    except LLMError as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                f"Model path unavailable ({exc}). POST /api/v1/correlations runs the "
                "deterministic investigation with no model."
            ),
        ) from exc
    except InvestigationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return InvestigationResponse(
        result=result,
        evidence_count=len(result.evidence),
        evidence_sources=sorted({item.source_type for item in result.evidence}),
    )


@router.post('/api/v1/investigations/report', tags=['investigation'])
def investigation_report(request: InvestigationRequest):
    try:
        result = InvestigationService().investigate(request)
    except LLMError as exc:
        raise HTTPException(status_code=503, detail=f"Model path unavailable ({exc}).") from exc
    except InvestigationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {'format': 'markdown', 'report': render_incident_report(result)}


@router.post(
    "/api/v1/correlations",
    response_model=CorrelationResponse,
    tags=["investigation"],
)
def correlate_incident(request: InvestigationRequest) -> CorrelationResponse:
    """Deterministic investigation: no model, no API key, no network required."""
    commits = []
    if request.github_repository:
        try:
            commits = commits_from_github(
                get_github_client(),
                request.github_repository,
                limit=request.max_commits,
            )
        except (GitHubClientError, ChangesError):
            commits = []
    correlation = correlate(request.log_content, commits)
    result = DeterministicInvestigator().investigate(request, commits, correlation=correlation)
    return CorrelationResponse(
        card=render_incident_card(result, correlation),
        result=result,
        findings=[
            Finding(id=finding_id, text=text) for finding_id, text in correlation.findings()
        ],
    )
