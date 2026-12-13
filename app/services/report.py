from app.models.incident import InvestigationResult


def render_incident_report(result: InvestigationResult) -> str:
    lines = [
        '# SRE Incident Report',
        '',
        '## Incident',
        f'- **Title:** {result.incident.title}',
        f'- **Severity:** {result.incident.severity}',
        f'- **Description:** {result.incident.description}',
        '',
        '## Root Cause',
        result.root_cause,
        '',
        f'**Confidence:** {result.confidence:.0%}',
        '',
        '## Summary',
        result.summary,
        '',
        '## Hypotheses',
    ]

    if result.hypotheses:
        for index, hypothesis in enumerate(result.hypotheses, start=1):
            supporting = ', '.join(hypothesis.supporting_evidence_ids) or 'None'
            contradicting = ', '.join(hypothesis.contradicting_evidence_ids) or 'None'
            lines.extend([
                f'### {index}. {hypothesis.title}',
                hypothesis.explanation,
                f'- Confidence: {hypothesis.confidence:.0%}',
                f'- Supporting evidence: {supporting}',
                f'- Contradicting evidence: {contradicting}',
                '',
            ])
    else:
        lines.extend(['No additional hypotheses were generated.', ''])

    if result.timeline:
        lines.extend(['## Timeline', ''])
        for event in result.timeline:
            lines.append(f'- `{event.at or "unknown"}` **{event.kind}** {event.description}')
        lines.append('')

    if result.suspects:
        lines.extend(['## Suspect Changes', ''])
        for suspect in result.suspects:
            delta = (
                f'{suspect.minutes_before_onset:.0f} min before onset'
                if suspect.minutes_before_onset is not None
                else 'timing unknown'
            )
            lines.extend([
                f'### {suspect.sha[:12]} - {suspect.message}',
                f'- Score: {suspect.score:.2f} ({delta})',
                f'- Files: {", ".join(suspect.files[:10]) or "not available"}',
            ])
            lines.extend(f'- {reason}' for reason in suspect.reasons)
            lines.extend(f'- Signal: {signal}' for signal in suspect.signals)
            lines.append('')

    lines.extend(['## Evidence', ''])
    for item in result.evidence:
        lines.extend([
            f'### {item.id}',
            f'- Source: {item.source_type}',
            f'- Reference: {item.source_ref}',
            f'- Relevance: {item.relevance:.0%}',
            '',
            '```text',
            item.content[:4000],
            '```',
            '',
        ])

    lines.extend([
        '## Recommended Remediation',
        result.remediation.summary,
        '',
        result.remediation.rationale,
        '',
        f'**Human review required:** {result.remediation.human_review_required}',
        '',
        '## Limitations',
    ])
    if result.limitations:
        lines.extend(f'- {item}' for item in result.limitations)
    else:
        lines.append('- No additional limitations reported by the investigation model.')
    return '\n'.join(lines)