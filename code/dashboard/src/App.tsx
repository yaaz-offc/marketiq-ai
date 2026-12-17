import { useEffect, useState } from 'react'
import {
  Activity,
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  Database,
  DollarSign,
  FileCheck2,
  FlaskConical,
  Layers,
  Search,
  ShieldCheck,
  Sparkles,
} from 'lucide-react'

interface OverviewData {
  total_cases: number
  plans_generated: number
  total_budget_usd: number
  total_allocated_usd: number
  total_unallocated_usd: number
  utilization_pct: number
  objectives: Record<string, number>
  cases_with_creative_recs: number
  cases_with_comparisons: number
  llm_provider: string
  llm_model: string
  llm_calls: number
  llm_success: number
  llm_new?: number
  llm_fallback: number
  llm_cached: number
  total_input_tokens: number
  total_output_tokens: number
  total_tokens: number
  estimated_cost_usd: number | null
  eval_passed: number | null
  eval_failed: number | null
  pass_rate_pct: number | null
}

interface CaseSummary {
  case_id: string
  campaign_id: string
  as_of: string
  budget_usd: number
  allocated_usd: number
  unallocated_budget_usd: number
  objective: string
  secondary_metric: string
  secondary_operator: string
  secondary_limit_pct: number
  question: string
  used_llm?: boolean
  llm_provider?: string
  llm_cached?: boolean
}

interface CandidateItem {
  ad_variant_id: string
  scope_id: string
  region: string
  platform: string
  eligible: boolean
  scope_cap_usd: number | null
  ad_limit_usd: number | null
  spend_usd: number
  qualifying_outcomes: number | null
  primary_value: number | null
  primary_status: string
  secondary_value: number | null
  secondary_status: string
  meets_limit: boolean | null
  is_fundable: boolean
  ineligible_reason: string | null
}

interface CaseDetail {
  request: {
    case_id: string
    campaign_id: string
    question: string
    as_of: string
    decision_deadline: string
    budget_usd: number
    objective: string
    success_event: string
    secondary_metric: string
    secondary_operator: string
    secondary_limit_pct: number
  }
  brief: string
  warnings: string[]
  ads: Record<
    string,
    {
      ad_id: string
      ad_copy: string
      cta: string
      ad_source: string
      brand: string
      media_path: string | null
    }
  >
  candidates: CandidateItem[]
  plan: {
    allocations: { ad_variant_id: string; scope: { scope_id: string }; allocation_usd: number }[]
    unallocated_budget_usd: number
    creative_recommendations: {
      ad_variant_id: string | null
      element: string
      proposed_change: string
      reference?: string
      reason?: string
      source_id?: string
    }[]
    comparisons: {
      status: string
      comparison_id: string | null
      arms: string[]
      varied: string[]
      held_fixed: string[]
      finding?: string
      decision_rule?: string
      estimated_cost_usd?: number
      available_for_test_usd?: number
      fits_budget?: boolean
    }[]
    evidence_refs: { source_id: string; detail: string }[]
    rationale: string
    deterministic_rationale?: string
    llm_status?: {
      used_llm: boolean
      provider: string
      model: string
      cached?: boolean
      input_tokens?: number | null
      output_tokens?: number | null
      latency_ms?: number
      error?: string | null
    }
    violations: { code: string; message: string }[]
  }
}

interface ActivityEvent {
  case_id: string
  provider: string
  model: string
  status: 'success' | 'fallback' | 'cached'
  latency_ms: number
  retries: number
  input_tokens: number | null
  output_tokens: number | null
  total_tokens: number | null
  error: string | null
}

interface EvalData {
  evaluation_summary_lines: string[]
  usage_report_lines: string[]
  artifacts: { name: string; exists: boolean; size_bytes: number }[]
}

type TabKey = 'overview' | 'campaigns' | 'optimizer' | 'creative' | 'evidence' | 'activity' | 'evaluation'

export default function App() {
  const [tab, setTab] = useState<TabKey>('overview')
  const [overview, setOverview] = useState<OverviewData | null>(null)
  const [cases, setCases] = useState<CaseSummary[]>([])
  const [selectedCaseId, setSelectedCaseId] = useState<string | null>(null)
  const [caseDetail, setCaseDetail] = useState<CaseDetail | null>(null)
  const [activity, setActivity] = useState<{ events: ActivityEvent[]; total_events: number } | null>(null)
  const [activityFilter, setActivityFilter] = useState('')
  const [evalData, setEvalData] = useState<EvalData | null>(null)
  const [search, setSearch] = useState('')
  const [objectiveFilter, setObjectiveFilter] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [loadingDetail, setLoadingDetail] = useState(false)

  useEffect(() => {
    Promise.all([
      fetch('/api/overview').then((r) => r.json()),
      fetch('/api/cases?limit=150').then((r) => r.json()),
      fetch('/api/evaluation').then((r) => r.json()),
      fetch('/api/activity?limit=100').then((r) => r.json()),
    ])
      .then(([ov, cs, ev, act]) => {
        setOverview(ov)
        setCases(cs.cases || [])
        setEvalData(ev)
        setActivity({ events: act.events || [], total_events: act.total_events || 0 })
        if (cs.cases && cs.cases.length > 0) {
          setSelectedCaseId(cs.cases[0].case_id)
        }
      })
      .catch((err) => setError(`Backend API unreachable: ${err.message}. Start python code/marketiq/api.py.`))
  }, [])

  useEffect(() => {
    const params = new URLSearchParams({ limit: '150' })
    if (search) params.set('q', search)
    if (objectiveFilter) params.set('objective', objectiveFilter)
    fetch(`/api/cases?${params.toString()}`)
      .then((r) => r.json())
      .then((cs) => setCases(cs.cases || []))
      .catch(() => {})
  }, [search, objectiveFilter])

  useEffect(() => {
    const params = new URLSearchParams({ limit: '100' })
    if (activityFilter) params.set('status', activityFilter)
    fetch(`/api/activity?${params.toString()}`)
      .then((r) => r.json())
      .then((act) => setActivity({ events: act.events || [], total_events: act.total_events || 0 }))
      .catch(() => {})
  }, [activityFilter])

  useEffect(() => {
    if (!selectedCaseId) return
    setLoadingDetail(true)
    fetch(`/api/cases/${selectedCaseId}`)
      .then((r) => r.json())
      .then((d) => setCaseDetail(d))
      .catch(() => {})
      .finally(() => setLoadingDetail(false))
  }, [selectedCaseId])

  const showCaseSidebar = tab === 'campaigns' || tab === 'optimizer' || tab === 'creative' || tab === 'evidence'

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 flex flex-col">
      <header className="bg-white border-b border-slate-200 px-6 py-3.5 flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-9 h-9 rounded-lg bg-slate-900 text-white flex items-center justify-center font-bold text-sm">
            MQ
          </div>
          <div>
            <h1 className="text-base font-semibold tracking-tight text-slate-900">MarketIQ AI</h1>
            <p className="text-xs text-slate-500">Understand Markets. Optimize Every Move.</p>
          </div>
        </div>
        <nav aria-label="Main sections" className="flex flex-wrap items-center gap-1 bg-slate-100 p-1 rounded-lg">
          {(
            [
              ['overview', 'Executive Overview', BarChart3],
              ['campaigns', 'Campaign Intelligence', Layers],
              ['optimizer', 'Budget Optimizer', DollarSign],
              ['creative', 'Creative Intelligence', FlaskConical],
              ['evidence', 'Evidence Explorer', Database],
              ['activity', 'Agent Activity', Activity],
              ['evaluation', 'Evaluation', ShieldCheck],
            ] as const
          ).map(([key, label, Icon]) => (
            <button
              key={key}
              onClick={() => setTab(key)}
              className={`flex items-center gap-1.5 px-2.5 py-1.5 rounded-md text-xs font-medium transition ${
                tab === key ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              <Icon className="w-3.5 h-3.5" />
              {label}
            </button>
          ))}
        </nav>
      </header>

      <main className="flex-1 max-w-7xl w-full mx-auto p-6 space-y-6">
        {error && (
          <div className="bg-amber-50 border border-amber-200 text-amber-900 px-4 py-3 rounded-lg flex items-center gap-3 text-sm">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {tab === 'overview' && overview && (
          <div className="space-y-6">
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
              <StatCard
                label="Scored Requests"
                value={`${overview.plans_generated} / ${overview.total_cases}`}
                sub={`Evaluator: ${overview.eval_passed ?? 'N/A'} pass, ${overview.eval_failed ?? 'N/A'} fail`}
                icon={<Database className="w-4 h-4 text-slate-500" />}
              />
              <StatCard
                label="Total Budget & Allocation"
                value={`$${overview.total_allocated_usd.toLocaleString()} / $${overview.total_budget_usd.toLocaleString()}`}
                sub={`${overview.utilization_pct}% utilized | $${overview.total_unallocated_usd.toLocaleString()} held`}
                icon={<DollarSign className="w-4 h-4 text-emerald-600" />}
              />
              <StatCard
                label="Live LLM vs Deterministic"
                value={`${overview.llm_success} live / ${overview.llm_fallback} deterministic`}
                sub={`${overview.llm_new ?? 0} new (${overview.llm_provider}) | ${overview.llm_cached} cached`}
                icon={<Sparkles className="w-4 h-4 text-indigo-600" />}
              />
              <StatCard
                label="Recorded Token Usage"
                value={`${overview.total_tokens.toLocaleString()} tokens`}
                sub={`${overview.total_input_tokens.toLocaleString()} in | ${overview.total_output_tokens.toLocaleString()} out | Cost: ${
                  overview.estimated_cost_usd !== null ? `$${overview.estimated_cost_usd.toFixed(4)}` : 'N/A'
                }`}
                icon={<Activity className="w-4 h-4 text-amber-600" />}
              />
            </div>

            {overview.plans_generated === 0 && (
              <div className="rounded-xl border border-amber-200 bg-amber-50 px-5 py-4 text-sm text-amber-900">
                <div className="flex items-start gap-3">
                  <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0" />
                  <div>
                    <p className="font-semibold">No generated plans are loaded</p>
                    <p className="mt-1 text-xs leading-5">
                      Run <code className="rounded bg-amber-100 px-1.5 py-0.5 font-mono">python code/main.py</code> from the
                      project root, then restart the backend API to populate allocations, metrics, and evidence.
                    </p>
                  </div>
                </div>
              </div>
            )}
            {overview.llm_fallback > 0 && (
              <div className="bg-amber-50 border border-amber-200 text-amber-900 px-4 py-3 rounded-lg flex items-start gap-3 text-xs">
                <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                <div>
                  <span className="font-semibold">Hybrid Execution Notice:</span> {overview.llm_success} requests have live LLM
                  rationales ({overview.llm_new ?? 0} newly generated via <code>{overview.llm_provider}</code>,{' '}
                  {overview.llm_cached} cached from prior runs) and {overview.llm_fallback} use deterministic synthesis. All
                  budget allocations, metrics, and constraint checks are 100% deterministic.
                </div>
              </div>
            )}

            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
              <div className="bg-white border border-slate-200 rounded-xl p-5 space-y-4">
                <h2 className="text-sm font-semibold text-slate-900">Objective Distribution</h2>
                <div className="space-y-3">
                  {Object.entries(overview.objectives).map(([obj, count]) => {
                    const pct = Math.round((count / overview.total_cases) * 100)
                    return (
                      <div key={obj} className="space-y-1">
                        <div className="flex justify-between text-xs font-medium text-slate-700">
                          <span>{obj}</span>
                          <span>
                            {count} ({pct}%)
                          </span>
                        </div>
                        <div className="h-2 bg-slate-100 rounded-full overflow-hidden">
                          <div className="h-full bg-slate-900 rounded-full" style={{ width: `${pct}%` }} />
                        </div>
                      </div>
                    )
                  })}
                </div>
              </div>

              <div className="bg-white border border-slate-200 rounded-xl p-5 space-y-3">
                <h2 className="text-sm font-semibold text-slate-900">Evidence & Experiment Coverage</h2>
                <div className="grid grid-cols-2 gap-4 pt-2">
                  <div className="p-4 bg-slate-50 rounded-lg border border-slate-100">
                    <div className="text-2xl font-semibold text-slate-900">{overview.cases_with_comparisons}</div>
                    <div className="text-xs text-slate-600 mt-1">Cases with A/B comparisons</div>
                  </div>
                  <div className="p-4 bg-slate-50 rounded-lg border border-slate-100">
                    <div className="text-2xl font-semibold text-slate-900">{overview.cases_with_creative_recs}</div>
                    <div className="text-xs text-slate-600 mt-1">Cases with creative recommendations</div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        )}

        {showCaseSidebar && (
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
            <div className="lg:col-span-4 bg-white border border-slate-200 rounded-xl flex flex-col max-h-[76vh]">
              <div className="p-3.5 border-b border-slate-200 space-y-2.5">
                <div className="relative">
                  <Search className="w-4 h-4 text-slate-400 absolute left-3 top-2.5" />
                  <input
                    aria-label="Search cases"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    placeholder="Search case_id, campaign_id, text..."
                    className="w-full pl-9 pr-3 py-1.5 text-xs border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-slate-900"
                  />
                </div>
                <select
                  aria-label="Filter by objective"
                  value={objectiveFilter}
                  onChange={(e) => setObjectiveFilter(e.target.value)}
                  className="w-full px-3 py-1.5 text-xs border border-slate-200 rounded-lg bg-white"
                >
                  <option value="">All Objectives</option>
                  <option value="cost_per_outcome">cost_per_outcome</option>
                  <option value="net_value">net_value</option>
                  <option value="max_confirmed_outcomes">max_confirmed_outcomes</option>
                </select>
              </div>
              <div className="overflow-y-auto divide-y divide-slate-100">
                {cases.map((c) => (
                  <button
                    key={c.case_id}
                    onClick={() => setSelectedCaseId(c.case_id)}
                    className={`w-full text-left p-3 hover:bg-slate-50 transition ${
                      selectedCaseId === c.case_id ? 'bg-slate-100' : ''
                    }`}
                  >
                    <div className="flex items-center justify-between text-xs font-semibold text-slate-900">
                      <span>
                        {c.case_id} | {c.campaign_id}
                      </span>
                      <span className="text-emerald-700">
                        ${c.allocated_usd} / ${c.budget_usd}
                      </span>
                    </div>
                    <div className="flex items-center justify-between text-[11px] text-slate-500 mt-0.5">
                      <span>{c.objective}</span>
                      <span className={c.used_llm ? 'text-indigo-600 font-medium' : 'text-slate-400'}>
                        {c.used_llm
                          ? `${c.llm_provider || 'LLM'}${c.llm_cached ? ' (cached)' : ' (new)'}`
                          : 'Deterministic'}
                      </span>
                    </div>
                  </button>
                ))}
              </div>
            </div>

            <div className="lg:col-span-8 bg-white border border-slate-200 rounded-xl p-5 space-y-5 max-h-[76vh] overflow-y-auto">
              {loadingDetail && <div className="text-sm text-slate-500">Loading case evidence...</div>}
              {!loadingDetail && caseDetail && (
                <>
                  <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-100 pb-3">
                    <div>
                      <div className="text-xs font-medium text-slate-500">
                        {caseDetail.request.case_id} | {caseDetail.request.campaign_id} | Cutoff {caseDetail.request.as_of}
                      </div>
                      <h2 className="text-base font-semibold text-slate-900 mt-0.5">
                        {caseDetail.request.objective} ({caseDetail.request.secondary_metric}{' '}
                        {caseDetail.request.secondary_operator} {caseDetail.request.secondary_limit_pct}%)
                      </h2>
                    </div>
                    <span
                      className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-medium ${
                        caseDetail.plan.violations.length === 0
                          ? 'bg-emerald-50 text-emerald-700'
                          : 'bg-red-50 text-red-700'
                      }`}
                    >
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      {caseDetail.plan.violations.length === 0 ? 'Constraints Validated' : 'Violations Found'}
                    </span>
                  </div>

                  <p className="text-xs text-slate-700 bg-slate-50 p-3 rounded-lg border border-slate-100">
                    {caseDetail.request.question}
                  </p>

                  {tab === 'campaigns' && (
                    <div className="space-y-4">
                      <div>
                        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2">
                          Campaign Brief
                        </h3>
                        <pre className="text-xs bg-slate-50 p-3 rounded-lg border border-slate-100 whitespace-pre-wrap font-sans text-slate-700">
                          {caseDetail.brief || 'No brief text loaded.'}
                        </pre>
                      </div>
                      <div>
                        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2">
                          Ad Variants & Creative Copy ({Object.keys(caseDetail.ads).length})
                        </h3>
                        <div className="space-y-2">
                          {Object.values(caseDetail.ads).map((ad) => (
                            <div key={ad.ad_id} className="p-3 border border-slate-200 rounded-lg text-xs space-y-1">
                              <div className="font-semibold text-slate-900">
                                {ad.ad_id} ({ad.ad_source}) | CTA: {ad.cta}
                              </div>
                              <p className="text-slate-700">{ad.ad_copy}</p>
                              {ad.media_path && <div className="text-slate-400">Media: {ad.media_path}</div>}
                            </div>
                          ))}
                        </div>
                      </div>
                    </div>
                  )}

                  {tab === 'optimizer' && (
                    <div className="space-y-4">
                      <div className="space-y-2">
                        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                          Deterministic Allocations (Unallocated: ${caseDetail.plan.unallocated_budget_usd})
                        </h3>
                        {caseDetail.plan.allocations.length === 0 ? (
                          <div className="text-xs text-amber-800 bg-amber-50 p-3 rounded-lg">
                            No eligible placements met all constraints; entire ${caseDetail.request.budget_usd} held unallocated.
                          </div>
                        ) : (
                          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                            {caseDetail.plan.allocations.map((a, idx) => (
                              <div
                                key={idx}
                                className="p-3 border border-emerald-200 bg-emerald-50/50 rounded-lg flex justify-between items-center text-xs"
                              >
                                <span className="font-medium text-slate-900">
                                  {a.ad_variant_id} @ {a.scope.scope_id}
                                </span>
                                <span className="font-semibold text-emerald-700">${a.allocation_usd}</span>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>

                      <div className="space-y-1.5 border border-slate-200 rounded-lg p-3">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                            Explanation Rationale
                          </span>
                          {caseDetail.plan.llm_status?.used_llm ? (
                            <span className="px-2 py-0.5 rounded-full text-[11px] font-medium bg-indigo-50 text-indigo-700">
                              {caseDetail.plan.llm_status.cached ? 'Cached' : 'Live'} {caseDetail.plan.llm_status.provider} (
                              {caseDetail.plan.llm_status.model})  | {' '}
                              {(caseDetail.plan.llm_status.input_tokens ?? 0) +
                                (caseDetail.plan.llm_status.output_tokens ?? 0)}{' '}
                              tok
                            </span>
                          ) : (
                            <span className="px-2 py-0.5 rounded-full text-[11px] font-medium bg-slate-100 text-slate-600">
                              Deterministic Fallback
                            </span>
                          )}
                        </div>
                        <p className="text-xs text-slate-700">{caseDetail.plan.rationale}</p>
                      </div>

                      <div className="space-y-2">
                        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                          Candidate Metrics & Binding Constraints ({caseDetail.candidates.length})
                        </h3>
                        <div className="overflow-x-auto border border-slate-200 rounded-lg">
                          <table className="w-full text-xs text-left">
                            <thead className="bg-slate-50 text-slate-600 border-b border-slate-200">
                              <tr>
                                <th className="p-2">Ad / Scope</th>
                                <th className="p-2">Region</th>
                                <th className="p-2">Caps (Scope / Ad)</th>
                                <th className="p-2">Primary</th>
                                <th className="p-2">Secondary</th>
                                <th className="p-2">Decision</th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-slate-100">
                              {caseDetail.candidates.map((c) => (
                                <tr key={`${c.ad_variant_id}-${c.scope_id}`}>
                                  <td className="p-2 font-medium">
                                    {c.ad_variant_id} / {c.scope_id}
                                  </td>
                                  <td className="p-2">{c.region}</td>
                                  <td className="p-2">
                                    ${c.scope_cap_usd ?? 0} / {c.ad_limit_usd !== null ? `$${c.ad_limit_usd}` : 'N/A'}
                                  </td>
                                  <td className="p-2">{c.primary_value ?? c.primary_status}</td>
                                  <td className="p-2">
                                    {c.secondary_value !== null ? `${c.secondary_value}%` : c.secondary_status}
                                  </td>
                                  <td className="p-2">
                                    {c.is_fundable ? (
                                      <span className="text-emerald-700 font-medium">Fundable</span>
                                    ) : (
                                      <span className="text-slate-500">{c.ineligible_reason}</span>
                                    )}
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    </div>
                  )}

                  {tab === 'creative' && (
                    <div className="space-y-4">
                      <div className="bg-slate-50 border border-slate-200 rounded-lg p-3 text-xs text-slate-600">
                        Note: Creative recommendations are derived from structured A/B test tables and video segment
                        engagement timestamps (`video_segment_metrics.sqlite`). Automated raw pixel/video vision inspection is
                        not enabled in this offline build.
                      </div>
                      <div>
                        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2">
                          A/B Comparisons ({caseDetail.plan.comparisons.length})
                        </h3>
                        {caseDetail.plan.comparisons.length === 0 ? (
                          <p className="text-xs text-slate-500">No A/B comparisons recorded or proposed for this case.</p>
                        ) : (
                          caseDetail.plan.comparisons.map((cp, i) => (
                            <div key={i} className="p-3 border border-slate-200 rounded-lg space-y-1 text-xs mb-2">
                              <div className="font-semibold text-slate-900">
                                {cp.status.toUpperCase()} {cp.comparison_id || '(Proposed Test)'}
                              </div>
                              <div className="text-slate-600">Arms: {cp.arms.join(' vs ')}</div>
                              {cp.finding && <p className="text-slate-700">{cp.finding}</p>}
                              {cp.decision_rule && <p className="text-indigo-700">{cp.decision_rule}</p>}
                            </div>
                          ))
                        )}
                      </div>
                      <div>
                        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2">
                          Creative Recommendations ({caseDetail.plan.creative_recommendations.length})
                        </h3>
                        {caseDetail.plan.creative_recommendations.length === 0 ? (
                          <p className="text-xs text-slate-500">No creative edits triggered for this case.</p>
                        ) : (
                          caseDetail.plan.creative_recommendations.map((cr, i) => (
                            <div key={i} className="p-3 border border-slate-200 rounded-lg space-y-1 text-xs mb-2">
                              <div className="font-semibold text-slate-900">
                                {cr.ad_variant_id || 'New Creative'} | {cr.element}{' '}
                                {cr.reference ? `(${cr.reference})` : ''} {cr.source_id ? `[${cr.source_id}]` : ''}
                              </div>
                              <p className="text-slate-700">{cr.proposed_change}</p>
                              {cr.reason && <p className="text-slate-500">{cr.reason}</p>}
                            </div>
                          ))
                        )}
                      </div>
                    </div>
                  )}

                  {tab === 'evidence' && (
                    <div className="space-y-4">
                      {caseDetail.warnings.length > 0 && (
                        <div className="bg-amber-50 border border-amber-200 rounded-lg p-3 space-y-1">
                          <div className="text-xs font-semibold text-amber-900">
                            Temporal & Data-Quality Traps Handled ({caseDetail.warnings.length})
                          </div>
                          <ul className="list-disc pl-4 text-xs text-amber-800 space-y-0.5">
                            {caseDetail.warnings.map((w, i) => (
                              <li key={i}>{w}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                      <div>
                        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2">
                          Verified Evidence Citations ({caseDetail.plan.evidence_refs.length})
                        </h3>
                        <div className="divide-y divide-slate-100 border border-slate-200 rounded-lg">
                          {caseDetail.plan.evidence_refs.map((ref, idx) => (
                            <div key={idx} className="p-2.5 text-xs flex gap-3">
                              <span className="font-mono font-semibold text-slate-700 shrink-0">{ref.source_id}</span>
                              <span className="text-slate-600">{ref.detail}</span>
                            </div>
                          ))}
                        </div>
                      </div>
                    </div>
                  )}
                </>
              )}
            </div>
          </div>
        )}

        {tab === 'activity' && activity && (
          <div className="bg-white border border-slate-200 rounded-xl p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-sm font-semibold text-slate-900">
                  Recorded Agent Activity ({activity.total_events} persisted records)
                </h2>
                <p className="text-xs text-slate-500">
                  Source: code/evaluation/usage_log.json (genuine recorded events only)
                </p>
              </div>
              <select
                aria-label="Filter activity status"
                value={activityFilter}
                onChange={(e) => setActivityFilter(e.target.value)}
                className="px-3 py-1.5 text-xs border border-slate-200 rounded-lg bg-white"
              >
                <option value="">All Statuses</option>
                <option value="success">Live Gemini Success</option>
                <option value="fallback">Deterministic Fallback</option>
                <option value="cached">Cached Reuse</option>
              </select>
            </div>
            <div className="overflow-x-auto border border-slate-200 rounded-lg max-h-[65vh]">
              <table className="w-full text-xs text-left">
                <thead className="bg-slate-50 text-slate-600 border-b border-slate-200 sticky top-0">
                  <tr>
                    <th className="p-2.5">Case ID</th>
                    <th className="p-2.5">Provider / Model</th>
                    <th className="p-2.5">Status</th>
                    <th className="p-2.5">Tokens (In/Out)</th>
                    <th className="p-2.5">Latency</th>
                    <th className="p-2.5">Note / Error</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {activity.events.map((ev, i) => (
                    <tr key={`${ev.case_id}-${i}`}>
                      <td className="p-2.5 font-mono font-medium">{ev.case_id}</td>
                      <td className="p-2.5">
                        {ev.provider} ({ev.model})
                      </td>
                      <td className="p-2.5">
                        <span
                          className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${
                            ev.status === 'success'
                              ? 'bg-emerald-50 text-emerald-700'
                              : ev.status === 'cached'
                                ? 'bg-indigo-50 text-indigo-700'
                                : 'bg-amber-50 text-amber-800'
                          }`}
                        >
                          {ev.status}
                        </span>
                      </td>
                      <td className="p-2.5">
                        {ev.total_tokens !== null ? `${ev.input_tokens}/${ev.output_tokens} (${ev.total_tokens})` : 'N/A'}
                      </td>
                      <td className="p-2.5">{ev.latency_ms} ms</td>
                      <td className="p-2.5 text-slate-500 max-w-xs truncate">{ev.error || 'OK'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {tab === 'evaluation' && evalData && (
          <div className="space-y-6">
            <div className="bg-white border border-slate-200 rounded-xl p-5 space-y-3">
              <div className="flex items-center gap-2 font-semibold text-sm text-slate-900">
                <FileCheck2 className="w-4 h-4 text-slate-700" />
                Project Artifacts Status
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                {evalData.artifacts.map((art) => (
                  <div key={art.name} className="p-3 border border-slate-200 rounded-lg flex justify-between text-xs">
                    <span className="font-mono font-medium text-slate-800">{art.name}</span>
                    <span className={art.exists ? 'text-emerald-700 font-semibold' : 'text-red-600'}>
                      {art.exists ? `${(art.size_bytes / 1024).toFixed(1)} KB` : 'Missing'}
                    </span>
                  </div>
                ))}
              </div>
            </div>
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
              <div className="bg-white border border-slate-200 rounded-xl p-5 space-y-3">
                <div className="flex items-center gap-2 font-semibold text-sm text-slate-900">
                  <Activity className="w-4 h-4 text-emerald-600" />
                  Independent Evaluator Summary
                </div>
                <pre className="text-xs bg-slate-50 p-4 rounded-lg border border-slate-100 whitespace-pre-wrap font-mono text-slate-700">
                  {evalData.evaluation_summary_lines.join('\n') || 'Run python code/evaluation/main.py to generate.'}
                </pre>
              </div>
              <div className="bg-white border border-slate-200 rounded-xl p-5 space-y-3">
                <div className="flex items-center gap-2 font-semibold text-sm text-slate-900">
                  <Sparkles className="w-4 h-4 text-indigo-600" />
                  Token Usage & Cost Report
                </div>
                <pre className="text-xs bg-slate-50 p-4 rounded-lg border border-slate-100 whitespace-pre-wrap font-mono text-slate-700">
                  {evalData.usage_report_lines.join('\n') || 'No usage report found.'}
                </pre>
              </div>
            </div>
          </div>
        )}
      </main>
    </div>
  )
}

function StatCard({
  label,
  value,
  sub,
  icon,
}: {
  label: string
  value: string
  sub: string
  icon: React.ReactNode
}) {
  return (
    <div className="bg-white border border-slate-200 rounded-xl p-4 space-y-1">
      <div className="flex items-center justify-between text-xs font-medium text-slate-500">
        <span>{label}</span>
        {icon}
      </div>
      <div className="text-lg font-semibold text-slate-900">{value}</div>
      <div className="text-xs text-slate-500">{sub}</div>
    </div>
  )
}