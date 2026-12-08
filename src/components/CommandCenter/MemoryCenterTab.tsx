import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  Archive,
  Database,
  Download,
  Edit3,
  FolderGit2,
  History,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
  Trash2,
  Check,
  X
} from 'lucide-react';
import {
  ConversationSummaryRecord,
  localBrainClient,
  MemoryOverviewResponse,
  MemoryRecord,
  ProjectMemorySpace,
  RetrievalHistoryRecord,
  TaskRestorationBrief
} from '../../services/localBrainClient';

interface MemoryCenterTabProps {
  backendReachable: boolean;
}

type SubView = 'overview' | 'memories' | 'projects' | 'summaries' | 'retrievals' | 'continuity';

const CATEGORIES = [
  'preference',
  'project',
  'completed_task',
  'decision',
  'constraint',
  'goal',
  'unfinished_work',
  'bug',
  'milestone',
  'architecture',
  'general'
];

export const MemoryCenterTab: React.FC<MemoryCenterTabProps> = ({ backendReachable }) => {
  const [subView, setSubView] = useState<SubView>('overview');
  const [loading, setLoading] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [overview, setOverview] = useState<MemoryOverviewResponse | null>(null);
  const [memories, setMemories] = useState<MemoryRecord[]>([]);
  const [projects, setProjects] = useState<ProjectMemorySpace[]>([]);
  const [summaries, setSummaries] = useState<ConversationSummaryRecord[]>([]);
  const [retrievals, setRetrievals] = useState<RetrievalHistoryRecord[]>([]);
  const [unfinished, setUnfinished] = useState<TaskRestorationBrief[]>([]);

  // Search & filter state
  const [searchQuery, setSearchQuery] = useState('');
  const [filterProject, setFilterProject] = useState('');
  const [filterCategory, setFilterCategory] = useState('');
  const [filterStatus, setFilterStatus] = useState('active');
  const [searchMeta, setSearchMeta] = useState<string | null>(null);

  // Selected memory detail / edit state
  const [selectedMem, setSelectedMem] = useState<MemoryRecord | null>(null);
  const [editingValue, setEditingValue] = useState('');
  const [editingImportance, setEditingImportance] = useState(0.5);
  const [isEditing, setIsEditing] = useState(false);

  // New memory form
  const [newKey, setNewKey] = useState('');
  const [newValue, setNewValue] = useState('');
  const [newCat, setNewCat] = useState('preference');
  const [newProject, setNewProject] = useState('');
  const [newImportance, setNewImportance] = useState(0.6);

  // New project form
  const [projId, setProjId] = useState('');
  const [projName, setProjName] = useState('');
  const [projObjective, setProjObjective] = useState('');
  const [projStack, setProjStack] = useState('');

  const loadAll = useCallback(async () => {
    if (!backendReachable) return;
    setLoading(true);
    setError(null);
    try {
      const [ov, mems, projs, sums, rets, cont] = await Promise.all([
        localBrainClient.getMemoryOverview(),
        localBrainClient.listMemoryEntries({
          projectId: filterProject || undefined,
          category: filterCategory || undefined,
          status: filterStatus
        }),
        localBrainClient.listProjects(),
        localBrainClient.listConversationSummaries(30),
        localBrainClient.listRetrievalHistory(40),
        localBrainClient.listUnfinishedTasks(20)
      ]);
      setOverview(ov);
      setMemories(mems);
      setProjects(projs);
      setSummaries(sums);
      setRetrievals(rets);
      setUnfinished(cont);
    } finally {
      setLoading(false);
    }
  }, [backendReachable, filterProject, filterCategory, filterStatus]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleSearch = async () => {
    if (!searchQuery.trim()) {
      setSearchMeta(null);
      await loadAll();
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await localBrainClient.searchMemories({
        query: searchQuery.trim(),
        project_id: filterProject || null,
        include_global_preferences: true,
        limit: 12,
        token_budget: 600
      });
      if (!res) {
        setError('Memory search failed.');
        return;
      }
      setMemories(res.memories);
      setSearchMeta(`${res.memories.length} match(es) · ${res.strategy} · ${res.tokens_used}/${res.token_budget} est. tokens`);
      const rets = await localBrainClient.listRetrievalHistory(40);
      setRetrievals(rets);
    } finally {
      setLoading(false);
    }
  };

  const handleCreateMemory = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newKey.trim() || !newValue.trim()) return;
    setError(null);
    setNotice(null);
    const res = await localBrainClient.createMemoryEntry({
      category: newCat,
      key: newKey.trim(),
      value: newValue.trim(),
      project_id: newProject || null,
      importance: newImportance,
      user_approved: true
    });
    if (!res.ok) {
      setError(res.error || 'Could not save memory.');
      await loadAll();
      return;
    }
    setNewKey('');
    setNewValue('');
    setNotice('Saved user-approved memory locally.');
    await loadAll();
  };

  const handleSaveCorrection = async () => {
    if (!selectedMem || !editingValue.trim()) return;
    setError(null);
    const res = await localBrainClient.correctMemoryEntry(selectedMem.id, {
      value: editingValue.trim(),
      importance: editingImportance,
      user_approved: true
    });
    if (!res.ok) {
      setError(res.error || 'Failed to update memory.');
      return;
    }
    setSelectedMem(res.memory || null);
    setIsEditing(false);
    setNotice('Memory correction saved.');
    await loadAll();
  };

  const handleDeleteMemory = async (id: string) => {
    const ok = await localBrainClient.deleteMemoryEntry(id);
    if (!ok) {
      setError('Failed to delete memory.');
      return;
    }
    if (selectedMem?.id === id) setSelectedMem(null);
    setNotice('Memory permanently deleted.');
    await loadAll();
  };

  const handleToggleArchive = async (mem: MemoryRecord) => {
    const isArchived = mem.status === 'archived';
    const ok = isArchived
      ? await localBrainClient.restoreMemoryEntry(mem.id)
      : await localBrainClient.archiveMemoryEntry(mem.id);
    if (!ok) {
      setError(isArchived ? 'Failed to restore memory.' : 'Failed to archive memory.');
      return;
    }
    setSelectedMem(null);
    setNotice(isArchived ? 'Memory restored to active status.' : 'Memory archived (excluded from active retrieval).');
    await loadAll();
  };

  const handleExport = async () => {
    const bundle = await localBrainClient.exportMemories(filterProject || undefined);
    if (!bundle) {
      setError('Unable to export memories.');
      return;
    }
    const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `jarvis-memory-export-${filterProject || 'all'}.json`;
    a.click();
    URL.revokeObjectURL(url);
    setNotice('Exported redacted local memory snapshot (JSON).');
  };

  const handleRunLifecycle = async () => {
    setError(null);
    const report = await localBrainClient.runMemoryLifecycle(90);
    if (!report) {
      setError('Lifecycle maintenance failed.');
      return;
    }
    setNotice('Completed local lifecycle check (expiration, duplicate consolidation & outdated detection).');
    await loadAll();
  };

  const handleResolveConflict = async (conflictId: string, resolution: 'keep_existing' | 'accept_proposed') => {
    const ok = await localBrainClient.resolveMemoryConflict(conflictId, resolution);
    if (!ok) {
      setError('Failed to resolve conflict.');
      return;
    }
    setNotice(`Conflict resolved (${resolution.replace('_', ' ')}).`);
    await loadAll();
  };

  const handleCreateProject = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!projId.trim() || !projName.trim()) return;
    setError(null);
    const res = await localBrainClient.saveProject({
      project_id: projId.trim().toLowerCase().replace(/[^a-z0-9_-]/g, '-'),
      name: projName.trim(),
      objective: projObjective.trim(),
      tech_stack: projStack
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean),
      user_approved: true
    });
    if (!res.ok) {
      setError(res.error || 'Could not create project space.');
      return;
    }
    setProjId('');
    setProjName('');
    setProjObjective('');
    setProjStack('');
    setNotice('Project memory space saved.');
    await loadAll();
  };

  if (!backendReachable) {
    return (
      <div className="py-12 text-center text-cyan-300/70 text-[11px] space-y-1">
        <p>Start the local Python AI backend on 127.0.0.1:8000 to access the offline Memory Center.</p>
        <p className="text-[10px] text-cyan-400/60">All personal &amp; project memories stay strictly on your device in SQLite.</p>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-3 text-[11px] text-cyan-100">
      {/* Sub-navigation & actions */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap gap-1">
          {(
            [
              { id: 'overview', label: 'Overview' },
              { id: 'memories', label: `Memories (${overview?.health.active_memories ?? memories.length})` },
              { id: 'projects', label: `Projects (${projects.length})` },
              { id: 'summaries', label: `Summaries (${summaries.length})` },
              { id: 'retrievals', label: `Retrieval History (${retrievals.length})` },
              { id: 'continuity', label: `Unfinished (${unfinished.length})` }
            ] as const
          ).map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setSubView(item.id)}
              className={`px-2 py-1 rounded border text-[10px] transition ${
                subView === item.id
                  ? 'bg-cyan-500/25 border-cyan-400 text-white font-semibold'
                  : 'border-cyan-500/20 text-cyan-300/80 hover:bg-cyan-500/10'
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={handleExport}
            className="px-2 py-1 rounded border border-cyan-500/30 text-cyan-200 hover:bg-cyan-500/15 flex items-center gap-1 text-[10px]"
          >
            <Download className="w-3 h-3" /> Export JSON
          </button>
          <button
            type="button"
            onClick={() => void loadAll()}
            disabled={loading}
            className="px-2 py-1 rounded border border-cyan-500/30 text-cyan-200 hover:bg-cyan-500/15 flex items-center gap-1 text-[10px]"
          >
            <RefreshCw className={`w-3 h-3 ${loading ? 'animate-spin' : ''}`} /> Refresh
          </button>
        </div>
      </div>

      {notice && (
        <div className="px-2.5 py-1.5 rounded border border-emerald-400/40 bg-emerald-500/10 text-emerald-200 text-[10px] flex justify-between items-center">
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice(null)}><X className="w-3 h-3" /></button>
        </div>
      )}
      {error && (
        <div className="px-2.5 py-1.5 rounded border border-rose-400/40 bg-rose-500/10 text-rose-200 text-[10px] flex justify-between items-center">
          <span>{error}</span>
          <button type="button" onClick={() => setError(null)}><X className="w-3 h-3" /></button>
        </div>
      )}

      {/* OVERVIEW */}
      {subView === 'overview' && (
        <div className="space-y-3">
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
            <div className="p-2.5 rounded-lg bg-black/40 border border-cyan-500/20">
              <div className="text-[10px] text-cyan-400/75">Active Memories</div>
              <div className="text-lg font-bold text-white">{overview?.health.active_memories ?? 0}</div>
            </div>
            <div className="p-2.5 rounded-lg bg-black/40 border border-cyan-500/20">
              <div className="text-[10px] text-cyan-400/75">Project Spaces</div>
              <div className="text-lg font-bold text-white">{overview?.health.projects_count ?? 0}</div>
            </div>
            <div className="p-2.5 rounded-lg bg-black/40 border border-cyan-500/20">
              <div className="text-[10px] text-cyan-400/75">Pending Conflicts</div>
              <div className="text-lg font-bold text-amber-300">{overview?.health.pending_conflicts_count ?? 0}</div>
            </div>
            <div className="p-2.5 rounded-lg bg-black/40 border border-cyan-500/20">
              <div className="text-[10px] text-cyan-400/75">Storage Size</div>
              <div className="text-lg font-bold text-white">
                {overview ? `${(overview.health.db_size_bytes / 1024).toFixed(1)} KB` : '—'}
              </div>
            </div>
          </div>

          <div className="p-3 rounded-lg bg-black/40 border border-cyan-500/20 flex flex-wrap items-center justify-between gap-2 text-[10px]">
            <div className="space-y-0.5">
              <div className="flex items-center gap-1.5 text-emerald-300 font-semibold">
                <ShieldCheck className="w-3.5 h-3.5" /> Local-Only SQLite ({overview?.health.journal_mode?.toUpperCase() || 'WAL'})
              </div>
              <div className="text-cyan-300/75">
                Retrieval mode: <span className="text-white">{overview?.embedding.mode || 'keyword_only'}</span> · Secrets blocked &amp; retrieved text isolated as untrusted context.
              </div>
            </div>
            <button
              type="button"
              onClick={handleRunLifecycle}
              className="px-2.5 py-1.5 rounded bg-cyan-500/20 border border-cyan-400/50 text-cyan-100 hover:bg-cyan-500/30 flex items-center gap-1"
            >
              <Sparkles className="w-3 h-3" /> Run Lifecycle Maintenance
            </button>
          </div>

          {(overview?.pending_conflicts?.length ?? 0) > 0 && (
            <div className="p-3 rounded-lg bg-amber-500/10 border border-amber-400/40 space-y-2">
              <div className="text-amber-200 font-semibold flex items-center gap-1.5 text-[10px]">
                <AlertTriangle className="w-3.5 h-3.5" /> Pending Conflicting Memories (Manual Confirmation Required)
              </div>
              {overview!.pending_conflicts.map((c) => (
                <div key={c.conflict_id} className="p-2 rounded bg-black/50 border border-amber-400/25 space-y-1 text-[10px]">
                  <div className="text-white font-medium">
                    [{c.category}] {c.key} {c.project_id ? `· project:${c.project_id}` : '· global'}
                  </div>
                  <div className="text-cyan-300/80">Existing: {c.existing_value}</div>
                  <div className="text-amber-200">Proposed: {c.proposed_value}</div>
                  <div className="flex gap-1.5 pt-1">
                    <button
                      type="button"
                      onClick={() => void handleResolveConflict(c.conflict_id, 'keep_existing')}
                      className="px-2 py-0.5 rounded border border-cyan-400/40 text-cyan-200 hover:bg-cyan-500/15"
                    >
                      Keep Existing
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleResolveConflict(c.conflict_id, 'accept_proposed')}
                      className="px-2 py-0.5 rounded border border-amber-400/60 bg-amber-500/20 text-amber-100 hover:bg-amber-500/30"
                    >
                      Accept Proposed
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* MEMORIES + SEARCH + CREATE + DETAIL/EDIT */}
      {subView === 'memories' && (
        <div className="space-y-3">
          <div className="flex flex-wrap gap-1.5">
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && void handleSearch()}
              placeholder="Search memories by topic, decision, or preference..."
              className="flex-1 min-w-[180px] bg-black/50 border border-cyan-500/30 rounded px-2.5 py-1.5 text-cyan-100 text-[11px]"
            />
            <select
              value={filterProject}
              onChange={(e) => setFilterProject(e.target.value)}
              className="bg-black/50 border border-cyan-500/30 rounded px-2 py-1.5 text-[10px]"
            >
              <option value="">All scopes</option>
              {projects.map((p) => (
                <option key={p.project_id} value={p.project_id}>{p.name}</option>
              ))}
            </select>
            <select
              value={filterCategory}
              onChange={(e) => setFilterCategory(e.target.value)}
              className="bg-black/50 border border-cyan-500/30 rounded px-2 py-1.5 text-[10px]"
            >
              <option value="">All categories</option>
              {CATEGORIES.map((c) => (
                <option key={c} value={c}>{c}</option>
              ))}
            </select>
            <select
              value={filterStatus}
              onChange={(e) => setFilterStatus(e.target.value)}
              className="bg-black/50 border border-cyan-500/30 rounded px-2 py-1.5 text-[10px]"
            >
              <option value="active">Active</option>
              <option value="archived">Archived</option>
              <option value="outdated">Outdated</option>
              <option value="all">All statuses</option>
            </select>
            <button
              type="button"
              onClick={() => void handleSearch()}
              className="px-2.5 py-1.5 rounded bg-cyan-500 text-slate-950 font-semibold flex items-center gap-1 text-[10px]"
            >
              <Search className="w-3 h-3" /> Search
            </button>
          </div>
          {searchMeta && <div className="text-[10px] text-cyan-400/80">{searchMeta}</div>}

          <form onSubmit={handleCreateMemory} className="p-2.5 rounded-lg bg-black/40 border border-cyan-500/20 grid grid-cols-1 sm:grid-cols-12 gap-1.5 text-[10px]">
            <select value={newCat} onChange={(e) => setNewCat(e.target.value)} className="sm:col-span-2 bg-black/60 border border-cyan-500/30 rounded px-1.5 py-1">
              {CATEGORIES.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
            <select value={newProject} onChange={(e) => setNewProject(e.target.value)} className="sm:col-span-2 bg-black/60 border border-cyan-500/30 rounded px-1.5 py-1">
              <option value="">Global</option>
              {projects.map((p) => <option key={p.project_id} value={p.project_id}>{p.project_id}</option>)}
            </select>
            <input
              value={newKey}
              onChange={(e) => setNewKey(e.target.value)}
              placeholder="Key (e.g. editor_theme)"
              className="sm:col-span-2 bg-black/60 border border-cyan-500/30 rounded px-2 py-1"
            />
            <input
              value={newValue}
              onChange={(e) => setNewValue(e.target.value)}
              placeholder="User-approved value (no passwords/keys)"
              className="sm:col-span-4 bg-black/60 border border-cyan-500/30 rounded px-2 py-1"
            />
            <input
              type="number"
              min={0}
              max={1}
              step={0.1}
              value={newImportance}
              onChange={(e) => setNewImportance(Number(e.target.value))}
              title="Importance (0.0–1.0)"
              className="sm:col-span-1 bg-black/60 border border-cyan-500/30 rounded px-1 py-1"
            />
            <button type="submit" className="sm:col-span-1 rounded bg-cyan-500/25 border border-cyan-400 text-white hover:bg-cyan-500/40 flex items-center justify-center">
              <Plus className="w-3.5 h-3.5" />
            </button>
          </form>

          <div className="grid grid-cols-1 md:grid-cols-12 gap-2 max-h-[260px]">
            <div className="md:col-span-7 overflow-y-auto space-y-1.5 max-h-[260px] pr-1">
              {memories.length === 0 ? (
                <div className="py-8 text-center text-cyan-400/60 text-[10px]">No active memories match the current filter.</div>
              ) : (
                memories.map((m) => (
                  <div
                    key={m.id}
                    onClick={() => {
                      setSelectedMem(m);
                      setEditingValue(m.value);
                      setEditingImportance(m.importance);
                      setIsEditing(false);
                    }}
                    className={`p-2 rounded border cursor-pointer transition ${
                      selectedMem?.id === m.id
                        ? 'bg-cyan-500/20 border-cyan-400'
                        : 'bg-black/40 border-cyan-500/20 hover:border-cyan-400/50'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2 text-[10px]">
                      <span className="font-semibold text-white truncate">
                        [{m.category}] {m.key}
                      </span>
                      <span className="text-cyan-400/80 shrink-0">
                        {m.project_id ? `proj:${m.project_id}` : 'global'} · imp {m.importance.toFixed(1)}
                        {m.relevance_score != null ? ` · score ${m.relevance_score.toFixed(2)}` : ''}
                      </span>
                    </div>
                    <p className="text-[10px] text-cyan-200/80 line-clamp-2 mt-0.5">{m.value}</p>
                  </div>
                ))
              )}
            </div>

            <div className="md:col-span-5 p-2.5 rounded-lg bg-black/50 border border-cyan-500/25 space-y-2 text-[10px]">
              {!selectedMem ? (
                <div className="py-10 text-center text-cyan-400/60">Select a memory to inspect, correct, or delete.</div>
              ) : (
                <>
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-white">[{selectedMem.category}] {selectedMem.key}</span>
                    <div className="flex gap-1">
                      <button
                        type="button"
                        onClick={() => setIsEditing((v) => !v)}
                        className="p-1 rounded border border-cyan-500/30 text-cyan-200 hover:bg-cyan-500/20"
                        title="Edit / Correct"
                      >
                        <Edit3 className="w-3 h-3" />
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleToggleArchive(selectedMem)}
                        className="p-1 rounded border border-amber-400/40 text-amber-200 hover:bg-amber-500/20"
                        title={selectedMem.status === 'archived' ? 'Restore to active' : 'Archive memory'}
                      >
                        <Archive className="w-3 h-3" />
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleDeleteMemory(selectedMem.id)}
                        className="p-1 rounded border border-rose-400/40 text-rose-300 hover:bg-rose-500/20"
                        title="Delete permanently"
                      >
                        <Trash2 className="w-3 h-3" />
                      </button>
                    </div>
                  </div>
                  {isEditing ? (
                    <div className="space-y-1.5">
                      <textarea
                        rows={4}
                        value={editingValue}
                        onChange={(e) => setEditingValue(e.target.value)}
                        className="w-full bg-black/70 border border-cyan-400/50 rounded p-1.5 text-cyan-100"
                      />
                      <div className="flex items-center justify-between">
                        <label className="flex items-center gap-1">
                          <span>Importance:</span>
                          <input
                            type="number"
                            min={0}
                            max={1}
                            step={0.1}
                            value={editingImportance}
                            onChange={(e) => setEditingImportance(Number(e.target.value))}
                            className="w-14 bg-black/70 border border-cyan-500/30 rounded px-1 py-0.5"
                          />
                        </label>
                        <button
                          type="button"
                          onClick={() => void handleSaveCorrection()}
                          className="px-2 py-1 rounded bg-emerald-500/25 border border-emerald-400 text-emerald-100 flex items-center gap-1"
                        >
                          <Check className="w-3 h-3" /> Save Correction
                        </button>
                      </div>
                    </div>
                  ) : (
                    <p className="text-cyan-100 whitespace-pre-wrap break-words">{selectedMem.value}</p>
                  )}
                  <div className="border-t border-cyan-500/15 pt-1.5 space-y-0.5 text-cyan-400/80">
                    <div>ID: {selectedMem.id}</div>
                    <div>Scope: {selectedMem.project_id ? `project:${selectedMem.project_id}` : 'global'}</div>
                    <div>Source: {selectedMem.source} · Status: {selectedMem.status}</div>
                    <div>Access count: {selectedMem.access_count} · Embedding: {selectedMem.has_embedding ? 'cached' : 'keyword'}</div>
                  </div>
                </>
              )}
            </div>
          </div>
        </div>
      )}

      {/* PROJECTS */}
      {subView === 'projects' && (
        <div className="space-y-3">
          <form onSubmit={handleCreateProject} className="p-2.5 rounded-lg bg-black/40 border border-cyan-500/20 grid grid-cols-1 sm:grid-cols-12 gap-1.5 text-[10px]">
            <input value={projId} onChange={(e) => setProjId(e.target.value)} placeholder="project-id" className="sm:col-span-2 bg-black/60 border border-cyan-500/30 rounded px-2 py-1" />
            <input value={projName} onChange={(e) => setProjName(e.target.value)} placeholder="Project name" className="sm:col-span-3 bg-black/60 border border-cyan-500/30 rounded px-2 py-1" />
            <input value={projObjective} onChange={(e) => setProjObjective(e.target.value)} placeholder="Objective" className="sm:col-span-4 bg-black/60 border border-cyan-500/30 rounded px-2 py-1" />
            <input value={projStack} onChange={(e) => setProjStack(e.target.value)} placeholder="Stack (comma sep)" className="sm:col-span-2 bg-black/60 border border-cyan-500/30 rounded px-2 py-1" />
            <button type="submit" className="sm:col-span-1 rounded bg-cyan-500/25 border border-cyan-400 text-white hover:bg-cyan-500/40 flex items-center justify-center">
              <Plus className="w-3.5 h-3.5" />
            </button>
          </form>
          <div className="space-y-2 max-h-[260px] overflow-y-auto pr-1">
            {projects.length === 0 ? (
              <div className="py-8 text-center text-cyan-400/60 text-[10px]">No isolated project spaces yet.</div>
            ) : (
              projects.map((p) => (
                <div key={p.project_id} className="p-2.5 rounded-lg bg-black/40 border border-cyan-500/25 space-y-1 text-[10px]">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-1.5 font-semibold text-white">
                      <FolderGit2 className="w-3.5 h-3.5 text-cyan-300" />
                      {p.name} <span className="text-cyan-400/75">({p.project_id})</span>
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="text-cyan-300/80">{p.status} · {p.memory_count ?? 0} memories</span>
                      <button
                        type="button"
                        onClick={() => void localBrainClient.deleteProject(p.project_id, false).then(() => loadAll())}
                        className="text-rose-300 hover:text-rose-200"
                        title="Delete project space"
                      >
                        <Trash2 className="w-3 h-3" />
                      </button>
                    </div>
                  </div>
                  {p.objective && <p className="text-cyan-200/85">{p.objective}</p>}
                  {p.tech_stack.length > 0 && (
                    <div className="text-cyan-400/80">Stack: {p.tech_stack.join(', ')}</div>
                  )}
                  {p.known_bugs.length > 0 && (
                    <div className="text-amber-200/90">Known bugs: {p.known_bugs.join(' · ')}</div>
                  )}
                  {p.pending_work.length > 0 && (
                    <div className="text-cyan-300/80">Pending: {p.pending_work.join(' · ')}</div>
                  )}
                </div>
              ))
            )}
          </div>
        </div>
      )}

      {/* SUMMARIES */}
      {subView === 'summaries' && (
        <div className="space-y-2 max-h-[300px] overflow-y-auto pr-1">
          {summaries.length === 0 ? (
            <div className="py-8 text-center text-cyan-400/60 text-[10px]">No conversation summaries saved yet. Rolling summaries are stored automatically when long chats trim.</div>
          ) : (
            summaries.map((s) => (
              <div key={s.summary_id} className="p-2.5 rounded-lg bg-black/40 border border-cyan-500/20 space-y-1 text-[10px]">
                <div className="flex justify-between text-cyan-400/80">
                  <span>Session: {s.session_id} {s.project_id ? `· proj:${s.project_id}` : ''}</span>
                  <span>{s.turn_count} turns</span>
                </div>
                <p className="text-cyan-100">{s.summary_text}</p>
              </div>
            ))
          )}
        </div>
      )}

      {/* RETRIEVAL HISTORY */}
      {subView === 'retrievals' && (
        <div className="space-y-1.5 max-h-[300px] overflow-y-auto pr-1">
          {retrievals.length === 0 ? (
            <div className="py-8 text-center text-cyan-400/60 text-[10px]">No retrieval events logged yet.</div>
          ) : (
            retrievals.map((r) => (
              <div key={r.retrieval_id} className="p-2 rounded bg-black/40 border border-cyan-500/20 text-[10px] flex flex-wrap justify-between gap-2">
                <div className="flex items-center gap-1.5 text-white">
                  <History className="w-3 h-3 text-cyan-300" />
                  <span>{r.query || '(empty query)'}</span>
                  {r.project_id && <span className="text-cyan-400/75">· proj:{r.project_id}</span>}
                </div>
                <div className="text-cyan-300/80">
                  {r.returned_count} hit(s) · {r.strategy} · {r.tokens_used}/{r.token_budget} tok
                </div>
              </div>
            ))
          )}
        </div>
      )}

      {/* CROSS-SESSION CONTINUITY */}
      {subView === 'continuity' && (
        <div className="space-y-2 max-h-[300px] overflow-y-auto pr-1">
          {unfinished.length === 0 ? (
            <div className="py-8 text-center text-cyan-400/60 text-[10px]">No unfinished Phase 12 task checkpoints found.</div>
          ) : (
            unfinished.map((t) => (
              <div key={t.plan_id} className="p-2.5 rounded-lg bg-black/40 border border-cyan-500/25 space-y-1 text-[10px]">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-white flex items-center gap-1.5">
                    <Database className="w-3 h-3 text-cyan-300" /> {t.plan_id} ({t.status})
                  </span>
                  <span className="text-cyan-300">{t.completed_count}/{t.total_steps} completed</span>
                </div>
                <p className="text-cyan-100">{t.user_request}</p>
                <p className="text-cyan-300/80">{t.explanation}</p>
                {t.requires_confirmation_before_resume && (
                  <div className="text-amber-200 flex items-center gap-1">
                    <AlertTriangle className="w-3 h-3" /> Sensitive/approval-gated steps require confirmation before resuming in Unified Plan &amp; Tools.
                  </div>
                )}
              </div>
            ))
          )}
        </div>
      )}
    </div>
  );
};
