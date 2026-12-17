import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Activity,
  BookmarkPlus,
  CheckCircle2,
  Cpu,
  Database,
  Download,
  FileText,
  Laptop,
  LayoutDashboard,
  ListTodo,
  LogOut,
  MessageSquare,
  Plus,
  RefreshCw,
  Search,
  Send,
  Settings,
  Shield,
  Square,
  Trash2,
  XCircle
} from 'lucide-react';
import {
  platformClient,
  PlatformAuditLogItem,
  PlatformConversationDetail,
  PlatformConversationSummary,
  PlatformDeviceItem,
  PlatformDocumentItem,
  PlatformMemoryItem,
  PlatformStatusResponse,
  PlatformTaskItem,
  PlatformUserProfile
} from '../../services/platformClient';
import { AuthPortal } from './AuthPortal';

export type PlatformSectionId =
  | 'OVERVIEW'
  | 'CHAT'
  | 'MEMORY'
  | 'TASKS'
  | 'DOCUMENTS'
  | 'DEVICES'
  | 'ACCOUNT';

interface UniversalPlatformWorkspaceProps {
  onClose?: () => void;
}

const DESKTOP_NAV: Array<{ id: PlatformSectionId; label: string; icon: React.ReactNode }> = [
  { id: 'OVERVIEW', label: 'Overview', icon: <LayoutDashboard className="w-4 h-4" /> },
  { id: 'CHAT', label: 'AI Chat', icon: <MessageSquare className="w-4 h-4" /> },
  { id: 'MEMORY', label: 'Cloud Memory', icon: <Database className="w-4 h-4" /> },
  { id: 'TASKS', label: 'Tasks & Agents', icon: <ListTodo className="w-4 h-4" /> },
  { id: 'DOCUMENTS', label: 'Documents', icon: <FileText className="w-4 h-4" /> },
  { id: 'DEVICES', label: 'Devices', icon: <Laptop className="w-4 h-4" /> },
  { id: 'ACCOUNT', label: 'Account', icon: <Settings className="w-4 h-4" /> }
];

const MOBILE_PRIMARY_NAV: Array<{ id: PlatformSectionId; label: string; icon: React.ReactNode }> = [
  { id: 'OVERVIEW', label: 'Home', icon: <LayoutDashboard className="w-4 h-4" /> },
  { id: 'CHAT', label: 'Chat', icon: <MessageSquare className="w-4 h-4" /> },
  { id: 'MEMORY', label: 'Memory', icon: <Database className="w-4 h-4" /> },
  { id: 'DOCUMENTS', label: 'Docs', icon: <FileText className="w-4 h-4" /> },
  { id: 'ACCOUNT', label: 'Account', icon: <Settings className="w-4 h-4" /> }
];

export const UniversalPlatformWorkspace: React.FC<UniversalPlatformWorkspaceProps> = ({ onClose }) => {
  const [user, setUser] = useState<PlatformUserProfile | null>(null);
  const [section, setSection] = useState<PlatformSectionId>('OVERVIEW');
  const [platformStatus, setPlatformStatus] = useState<PlatformStatusResponse | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);

  // Domain states
  const [conversations, setConversations] = useState<PlatformConversationSummary[]>([]);
  const [activeConversation, setActiveConversation] = useState<PlatformConversationDetail | null>(null);
  const [chatInput, setChatInput] = useState('');
  const [streamingText, setStreamingText] = useState('');
  const [isStreaming, setIsStreaming] = useState(false);
  const [chatError, setChatError] = useState<string | null>(null);
  const chatAbortRef = useRef<AbortController | null>(null);

  const [memories, setMemories] = useState<PlatformMemoryItem[]>([]);
  const [memoryProjectFilter, setMemoryProjectFilter] = useState('');
  const [memoryQuery, setMemoryQuery] = useState('');
  const [newMemoryContent, setNewMemoryContent] = useState('');
  const [newMemoryProject, setNewMemoryProject] = useState('general');
  const [memoryFeedback, setMemoryFeedback] = useState<string | null>(null);

  const [tasks, setTasks] = useState<PlatformTaskItem[]>([]);
  const [newTaskTitle, setNewTaskTitle] = useState('');
  const [newTaskObjective, setNewTaskObjective] = useState('');
  const [newTaskApproval, setNewTaskApproval] = useState(false);

  const [documents, setDocuments] = useState<PlatformDocumentItem[]>([]);
  const [docTitle, setDocTitle] = useState('Project Briefing');
  const [docFormat, setDocFormat] = useState('pdf');
  const [docSubtitle, setDocSubtitle] = useState('Prepared on JARVIS Central Platform');

  const [devices, setDevices] = useState<PlatformDeviceItem[]>([]);
  const [pairName, setPairName] = useState('');
  const [pairPlatform, setPairPlatform] = useState('android');
  const [pendingPair, setPendingPair] = useState<{ deviceId: string; pairingCode: string } | null>(null);
  const [verifyCodeInput, setVerifyCodeInput] = useState('');

  const [auditLogs, setAuditLogs] = useState<PlatformAuditLogItem[]>([]);
  const [profileName, setProfileName] = useState('');
  const [retentionDays, setRetentionDays] = useState(90);
  const [deletePassword, setDeletePassword] = useState('');
  const [accountNotice, setAccountNotice] = useState<string | null>(null);

  const refreshStatus = useCallback(async () => {
    try {
      const st = await platformClient.getStatus();
      setPlatformStatus(st);
      setStatusError(null);
    } catch (err) {
      setStatusError(err instanceof Error ? err.message : 'Unable to reach central platform status.');
    }
  }, []);

  const refreshAllUserData = useCallback(async () => {
    if (!platformClient.hasSession()) return;
    try {
      const [convs, mems, tks, docs, devs, audits] = await Promise.all([
        platformClient.listConversations(),
        platformClient.listMemories(),
        platformClient.listTasks(),
        platformClient.listDocuments(),
        platformClient.listDevices(),
        platformClient.getAuditLogs(30)
      ]);
      setConversations(convs);
      setMemories(mems);
      setTasks(tks);
      setDocuments(docs);
      setDevices(devs);
      setAuditLogs(audits);
    } catch {
      // Errors handled individually during actions
    }
  }, []);

  useEffect(() => {
    void refreshStatus();
  }, [refreshStatus]);

  useEffect(() => {
    if (user) {
      setProfileName(user.displayName);
      setRetentionDays(user.retentionDays);
      void refreshAllUserData();
    }
  }, [user, refreshAllUserData]);

  const handleOpenConversation = async (id: string) => {
    const detail = await platformClient.getConversation(id);
    setActiveConversation(detail);
    setSection('CHAT');
  };

  const handleSendChat = async (e: React.FormEvent) => {
    e.preventDefault();
    const prompt = chatInput.trim();
    if (!prompt || isStreaming) return;
    setChatError(null);
    setIsStreaming(true);
    setStreamingText('');
    setChatInput('');

    const ctrl = new AbortController();
    chatAbortRef.current = ctrl;
    let convId = activeConversation?.conversationId;

    try {
      await platformClient.streamChat(
        {
          message: prompt,
          conversationId: convId,
          projectId: activeConversation?.projectId || 'general'
        },
        {
          onMeta: (m) => {
            if (m.conversationId) convId = m.conversationId;
          },
          onToken: (tok) => {
            setStreamingText((prev) => prev + tok);
          },
          onError: (msg) => {
            setChatError(msg);
          }
        },
        ctrl.signal
      );
      if (convId) {
        const updated = await platformClient.getConversation(convId);
        setActiveConversation(updated);
      }
      setConversations(await platformClient.listConversations());
    } catch (err) {
      if (!(err instanceof DOMException && err.name === 'AbortError')) {
        setChatError(err instanceof Error ? err.message : 'Central inference unavailable.');
      }
    } finally {
      setIsStreaming(false);
      setStreamingText('');
      chatAbortRef.current = null;
    }
  };

  const handleSaveReplyToMemory = async (content: string, conversationId: string) => {
    const res = await platformClient.addMemory({
      content,
      projectId: activeConversation?.projectId || 'general',
      category: 'insight',
      sourceType: 'explicit_chat_save',
      sourceConversationId: conversationId
    });
    setMemoryFeedback(
      res.duplicateDetected
        ? 'Memory already recorded in your vault.'
        : 'Saved approved note to Cloud Memory.'
    );
    setMemories(await platformClient.listMemories(memoryProjectFilter || undefined, memoryQuery || undefined));
  };

  const handleAddMemory = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newMemoryContent.trim()) return;
    const res = await platformClient.addMemory({
      content: newMemoryContent,
      projectId: newMemoryProject || 'general',
      category: 'user_note',
      sourceType: 'manual_entry'
    });
    setNewMemoryContent('');
    setMemoryFeedback(res.duplicateDetected ? 'Duplicate memory detected.' : 'Memory saved.');
    setMemories(await platformClient.listMemories(memoryProjectFilter || undefined, memoryQuery || undefined));
  };

  const handleExportMemories = async () => {
    const payload = await platformClient.exportMemories();
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `jarvis_memories_${user?.userId || 'export'}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleGenerateDocument = async (e: React.FormEvent) => {
    e.preventDefault();
    await platformClient.generateDocument({
      title: docTitle,
      format: docFormat,
      subtitle: docSubtitle
    });
    setDocuments(await platformClient.listDocuments());
  };

  const handleDownloadDocument = async (doc: PlatformDocumentItem) => {
    const blob = await platformClient.downloadDocumentBlob(doc.fileId);
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = doc.filename;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleCreateTask = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newTaskTitle.trim() || !newTaskObjective.trim()) return;
    await platformClient.createTask(newTaskTitle, newTaskObjective, newTaskApproval);
    setNewTaskTitle('');
    setNewTaskObjective('');
    setTasks(await platformClient.listTasks());
  };

  const handlePairDevice = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!pairName.trim()) return;
    const res = await platformClient.pairDevice(pairName, pairPlatform, ['sync', 'notifications']);
    setPendingPair({ deviceId: res.deviceId, pairingCode: res.pairingCode });
    setVerifyCodeInput(res.pairingCode);
    setPairName('');
    setDevices(await platformClient.listDevices());
  };

  const handleVerifyDevice = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!pendingPair) return;
    await platformClient.verifyDevice(pendingPair.deviceId, verifyCodeInput);
    setPendingPair(null);
    setVerifyCodeInput('');
    setDevices(await platformClient.listDevices());
  };

  if (!user) {
    return (
      <div className="w-full h-full overflow-y-auto bg-[#02060c]">
        <AuthPortal onAuthenticated={(u) => setUser(u)} onBack={onClose} />
      </div>
    );
  }

  const centralStatus = platformStatus?.centralModel?.status || 'UNAVAILABLE';
  const statusStyle =
    centralStatus === 'READY'
      ? 'border-emerald-500/40 bg-emerald-950/30 text-emerald-200'
      : 'border-amber-500/40 bg-amber-950/30 text-amber-200';
  const storageMode =
    platformStatus?.storage?.storageMode ||
    platformStatus?.storage?.storage_mode ||
    (platformStatus?.platformMode === 'FREE_DEMO' ? 'FREE_DEMO' : undefined);
  const isEphemeralDemoStorage =
    Boolean(platformStatus?.storage?.ephemeral) ||
    platformStatus?.storage?.persistent === false ||
    storageMode === 'FREE_DEMO';
  const storageWarning =
    platformStatus?.storage?.warning ||
    'FREE_DEMO temporary storage mode active: accounts, memories, and uploaded/generated files are ephemeral and may disappear on restart, redeploy, or spin-down.';

  return (
    <div className="w-full h-full flex flex-col bg-[#02060c] text-slate-100 overflow-hidden select-text">
      {/* Compact Top Bar (48px) */}
      <header className="h-12 px-3 sm:px-5 border-b border-cyan-500/20 bg-[#050c17] flex items-center justify-between gap-3 shrink-0">
        <div className="flex items-center gap-2.5 min-w-0">
          <img src="/jarvis-arc.svg" alt="JARVIS" className="w-5 h-5 shrink-0" />
          <span className="font-orbitron font-bold text-xs sm:text-sm tracking-wider text-white truncate">
            JARVIS UNIVERSAL PLATFORM
          </span>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <span className={`hidden sm:inline-flex items-center gap-1.5 px-2.5 py-1 rounded border text-[11px] font-mono ${statusStyle}`}>
            <Cpu className="w-3.5 h-3.5" />
            <span>CENTRAL AI: {centralStatus}</span>
          </span>

          {onClose && (
            <button
              type="button"
              onClick={onClose}
              className="min-h-[44px] sm:min-h-[34px] px-2.5 rounded border border-cyan-500/30 text-xs font-mono text-cyan-300 hover:text-white"
            >
              HUD
            </button>
          )}

          <button
            type="button"
            onClick={() => {
              void platformClient.logout().finally(() => setUser(null));
            }}
            aria-label="Sign Out"
            className="min-h-[44px] sm:min-h-[34px] px-2.5 rounded border border-slate-700 text-xs font-mono text-slate-300 hover:text-white flex items-center gap-1.5"
          >
            <LogOut className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">Sign Out</span>
          </button>
        </div>
      </header>

      {/* Main Responsive Body: Desktop Left Sidebar + Fluid Content Area */}
      <div className="flex-1 flex overflow-hidden">
        <aside className="hidden md:flex w-56 lg:w-60 border-r border-cyan-500/20 bg-[#040a14] flex-col p-3 gap-1 shrink-0">
          <div className="px-2.5 py-2 mb-2 rounded-lg bg-black/40 border border-cyan-500/20">
            <div className="text-xs font-orbitron font-bold text-white truncate">{user.displayName}</div>
            <div className="text-[11px] font-mono text-slate-400 truncate">{user.email}</div>
          </div>

          {DESKTOP_NAV.map((item) => {
            const active = section === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setSection(item.id)}
                className={`min-h-[44px] px-3 rounded-lg flex items-center gap-2.5 text-xs font-orbitron tracking-wider transition-colors ${
                  active
                    ? 'bg-cyan-500/20 border border-cyan-400/60 text-white font-bold'
                    : 'text-slate-300 hover:bg-cyan-500/10 hover:text-white border border-transparent'
                }`}
              >
                <span className={active ? 'text-cyan-400' : 'text-slate-400'}>{item.icon}</span>
                <span>{item.label}</span>
              </button>
            );
          })}
        </aside>

        {/* Scrollable Content Region (pb-20 on mobile to clear 56px bottom nav) */}
        <main className="flex-1 overflow-y-auto p-4 sm:p-6 pb-20 md:pb-6 space-y-6">
          {isEphemeralDemoStorage && (
            <div
              role="status"
              className="rounded-xl border border-amber-500/45 bg-amber-950/35 px-4 py-3 text-xs font-mono text-amber-200 max-w-6xl"
            >
              <span className="font-bold text-amber-100">FREE_DEMO STORAGE NOTICE:</span> {storageWarning}
            </div>
          )}

          {section === 'OVERVIEW' && (
            <div className="space-y-6 max-w-6xl">
              <div className={`rounded-xl border p-4 sm:p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4 ${statusStyle}`}>
                <div className="space-y-1">
                  <div className="text-xs font-orbitron font-bold tracking-wider">
                    CENTRAL INFERENCE STATUS: {centralStatus}
                  </div>
                  <p className="text-xs font-mono opacity-90">
                    {platformStatus?.centralModel?.detail || statusError || 'Checking central AI runtime...'}
                  </p>
                  <p className="text-[11px] font-mono opacity-75">
                    Model: {platformStatus?.centralModel?.modelId || 'Unassigned'} | Web access requires zero local installs.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => void refreshStatus()}
                  className="min-h-[44px] px-4 rounded-lg border border-current/30 text-xs font-mono flex items-center gap-2 self-start sm:self-center"
                >
                  <RefreshCw className="w-3.5 h-3.5" />
                  <span>Recheck</span>
                </button>
              </div>

              {/* Clean Metric Strip */}
              <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4">
                {[
                  { label: 'Conversations', value: conversations.length, action: () => setSection('CHAT') },
                  { label: 'Saved Memories', value: memories.length, action: () => setSection('MEMORY') },
                  { label: 'Tasks', value: tasks.length, action: () => setSection('TASKS') },
                  { label: 'Documents', value: documents.length, action: () => setSection('DOCUMENTS') }
                ].map((metric) => (
                  <button
                    key={metric.label}
                    type="button"
                    onClick={metric.action}
                    className="rounded-xl border border-cyan-500/25 bg-[#06101f] hover:border-cyan-400/60 p-4 text-left transition-colors"
                  >
                    <div className="text-[11px] font-mono text-slate-400">{metric.label}</div>
                    <div className="mt-1 text-2xl font-orbitron font-bold text-white tabular-nums">
                      {metric.value}
                    </div>
                  </button>
                ))}
              </div>

              {/* Secondary Shortcuts for Mobile (Tasks & Devices accessible right away) */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <button
                  type="button"
                  onClick={() => setSection('TASKS')}
                  className="min-h-[44px] rounded-xl border border-cyan-500/25 bg-[#06101f] p-4 flex items-center justify-between hover:border-cyan-400/50"
                >
                  <div>
                    <div className="font-orbitron font-bold text-sm text-white">Task & Agent Center</div>
                    <div className="text-xs font-mono text-slate-400">Plan, approve, and inspect task checkpoints</div>
                  </div>
                  <ListTodo className="w-5 h-5 text-cyan-400" />
                </button>
                <button
                  type="button"
                  onClick={() => setSection('DEVICES')}
                  className="min-h-[44px] rounded-xl border border-cyan-500/25 bg-[#06101f] p-4 flex items-center justify-between hover:border-cyan-400/50"
                >
                  <div>
                    <div className="font-orbitron font-bold text-sm text-white">Companion Devices</div>
                    <div className="text-xs font-mono text-slate-400">Optional pairing ({devices.length} registered)</div>
                  </div>
                  <Laptop className="w-5 h-5 text-cyan-400" />
                </button>
              </div>
            </div>
          )}

          {section === 'CHAT' && (
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 h-full max-w-6xl">
              {/* Conversation List */}
              <div className="lg:col-span-4 rounded-xl border border-cyan-500/25 bg-[#06101f] p-3 flex flex-col gap-3 max-h-[36vh] lg:max-h-none">
                <div className="flex items-center justify-between gap-2">
                  <h2 className="font-orbitron font-bold text-xs tracking-wider text-white">CONVERSATIONS</h2>
                  <button
                    type="button"
                    onClick={async () => {
                      const c = await platformClient.createConversation('New Chat Session', 'general');
                      setActiveConversation(c);
                      setConversations(await platformClient.listConversations());
                    }}
                    className="min-h-[44px] sm:min-h-[34px] px-3 rounded-lg bg-cyan-500/20 border border-cyan-400/50 text-xs font-mono text-white flex items-center gap-1"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    <span>New</span>
                  </button>
                </div>

                <div className="flex-1 overflow-y-auto space-y-1.5">
                  {conversations.map((c) => (
                    <div key={c.conversationId} className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => void handleOpenConversation(c.conversationId)}
                        className={`flex-1 min-h-[44px] px-3 py-2 rounded-lg text-left text-xs font-mono truncate border ${
                          activeConversation?.conversationId === c.conversationId
                            ? 'bg-cyan-500/20 border-cyan-400/60 text-white'
                            : 'bg-black/40 border-slate-800 text-slate-300 hover:border-cyan-500/40'
                        }`}
                      >
                        <div className="truncate font-semibold">{c.title}</div>
                        <div className="text-[10px] text-slate-400 tabular-nums">{c.messageCount} messages</div>
                      </button>
                      <button
                        type="button"
                        aria-label={`Delete conversation ${c.title}`}
                        onClick={async () => {
                          await platformClient.deleteConversation(c.conversationId);
                          if (activeConversation?.conversationId === c.conversationId) {
                            setActiveConversation(null);
                          }
                          setConversations(await platformClient.listConversations());
                        }}
                        className="min-w-[44px] min-h-[44px] flex items-center justify-center rounded-lg border border-slate-800 text-slate-400 hover:text-rose-400"
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    </div>
                  ))}
                  {conversations.length === 0 && (
                    <p className="text-xs font-mono text-slate-500 py-4 text-center">
                      No conversations yet. Send a message to begin.
                    </p>
                  )}
                </div>
              </div>

              {/* Active Chat Transcript & Input */}
              <div className="lg:col-span-8 rounded-xl border border-cyan-500/25 bg-[#06101f] p-4 flex flex-col gap-3 min-h-[50vh]">
                {chatError && (
                  <div role="alert" className="rounded-lg border border-amber-500/50 bg-amber-950/40 p-3 text-xs font-mono text-amber-200">
                    {chatError}
                  </div>
                )}
                {memoryFeedback && (
                  <div role="status" className="rounded-lg border border-emerald-500/40 bg-emerald-950/30 p-2.5 text-xs font-mono text-emerald-200 flex justify-between items-center">
                    <span>{memoryFeedback}</span>
                    <button type="button" onClick={() => setMemoryFeedback(null)} className="text-xs underline">
                      Dismiss
                    </button>
                  </div>
                )}

                <div className="flex-1 overflow-y-auto space-y-3 pr-1">
                  {(activeConversation?.messages || []).map((m, idx) => (
                    <div
                      key={`${m.timestamp}_${idx}`}
                      className={`rounded-xl p-3 text-sm leading-relaxed ${
                        m.role === 'user'
                          ? 'bg-cyan-500/15 border border-cyan-500/30 text-white ml-6'
                          : 'bg-black/50 border border-slate-800 text-slate-200 mr-6'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2 mb-1">
                        <span className="text-[10px] font-orbitron uppercase tracking-wider text-cyan-400">
                          {m.role}
                        </span>
                        {m.role === 'assistant' && activeConversation && (
                          <button
                            type="button"
                            onClick={() => void handleSaveReplyToMemory(m.content, activeConversation.conversationId)}
                            className="min-h-[32px] px-2 rounded border border-cyan-500/30 text-[11px] font-mono text-cyan-300 hover:text-white flex items-center gap-1"
                          >
                            <BookmarkPlus className="w-3.5 h-3.5" />
                            <span>Save to Memory</span>
                          </button>
                        )}
                      </div>
                      <p className="whitespace-pre-wrap">{m.content}</p>
                    </div>
                  ))}
                  {isStreaming && (
                    <div className="rounded-xl p-3 text-sm bg-black/50 border border-cyan-500/40 text-cyan-100 mr-6">
                      <div className="text-[10px] font-orbitron uppercase tracking-wider text-cyan-400 mb-1">
                        ASSISTANT (STREAMING)
                      </div>
                      <p className="whitespace-pre-wrap">{streamingText || 'Waiting for central model tokens...'}</p>
                    </div>
                  )}
                </div>

                <form onSubmit={handleSendChat} className="flex flex-col sm:flex-row gap-2 pt-2 border-t border-cyan-500/20">
                  <input
                    type="text"
                    value={chatInput}
                    onChange={(e) => setChatInput(e.target.value)}
                    placeholder="Ask JARVIS Central AI..."
                    className="flex-1 min-h-[44px] rounded-lg bg-black/60 border border-cyan-500/30 px-3 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-cyan-400"
                  />
                  {isStreaming ? (
                    <button
                      type="button"
                      onClick={() => chatAbortRef.current?.abort()}
                      className="min-h-[44px] px-4 rounded-lg bg-rose-600 hover:bg-rose-500 text-white font-orbitron text-xs font-bold flex items-center justify-center gap-1.5"
                    >
                      <Square className="w-3.5 h-3.5" />
                      <span>Stop</span>
                    </button>
                  ) : (
                    <button
                      type="submit"
                      className="min-h-[44px] px-4 rounded-lg bg-cyan-500 hover:bg-cyan-400 text-slate-950 font-orbitron text-xs font-bold flex items-center justify-center gap-1.5"
                    >
                      <Send className="w-3.5 h-3.5" />
                      <span>Send</span>
                    </button>
                  )}
                </form>
              </div>
            </div>
          )}

          {section === 'MEMORY' && (
            <div className="space-y-5 max-w-5xl">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div>
                  <h2 className="font-orbitron font-bold text-base text-white">CLOUD MEMORY VAULT</h2>
                  <p className="text-xs font-mono text-slate-400">
                    Explicitly saved user preferences and project facts. Raw chats are never auto-saved.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => void handleExportMemories()}
                  className="min-h-[44px] px-4 rounded-lg border border-cyan-500/40 text-xs font-mono text-cyan-200 hover:text-white flex items-center gap-2 self-start"
                >
                  <Download className="w-4 h-4" />
                  <span>Export JSON</span>
                </button>
              </div>

              <form onSubmit={handleAddMemory} className="grid grid-cols-1 sm:grid-cols-12 gap-2.5">
                <input
                  type="text"
                  value={newMemoryProject}
                  onChange={(e) => setNewMemoryProject(e.target.value)}
                  placeholder="Project ID"
                  className="sm:col-span-3 min-h-[44px] rounded-lg bg-[#06101f] border border-cyan-500/30 px-3 text-xs font-mono text-white"
                />
                <input
                  type="text"
                  value={newMemoryContent}
                  onChange={(e) => setNewMemoryContent(e.target.value)}
                  placeholder="Add verified preference or project fact..."
                  className="sm:col-span-7 min-h-[44px] rounded-lg bg-[#06101f] border border-cyan-500/30 px-3 text-sm text-white"
                />
                <button
                  type="submit"
                  className="sm:col-span-2 min-h-[44px] rounded-lg bg-cyan-500 hover:bg-cyan-400 text-slate-950 font-orbitron font-bold text-xs"
                >
                  Save
                </button>
              </form>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <div className="relative flex items-center">
                  <Search className="w-4 h-4 text-slate-400 absolute left-3 pointer-events-none" />
                  <input
                    type="text"
                    value={memoryQuery}
                    onChange={async (e) => {
                      const q = e.target.value;
                      setMemoryQuery(q);
                      setMemories(await platformClient.listMemories(memoryProjectFilter || undefined, q || undefined));
                    }}
                    placeholder="Search memories..."
                    className="w-full min-h-[44px] rounded-lg bg-[#06101f] border border-slate-800 pl-9 pr-3 text-xs font-mono text-white"
                  />
                </div>
                <input
                  type="text"
                  value={memoryProjectFilter}
                  onChange={async (e) => {
                    const p = e.target.value;
                    setMemoryProjectFilter(p);
                    setMemories(await platformClient.listMemories(p || undefined, memoryQuery || undefined));
                  }}
                  placeholder="Filter by project..."
                  className="min-h-[44px] rounded-lg bg-[#06101f] border border-slate-800 px-3 text-xs font-mono text-white"
                />
              </div>

              <div className="space-y-2.5">
                {memories.map((m) => (
                  <div key={m.memoryId} className="rounded-xl border border-slate-800 bg-[#06101f] p-4 flex flex-col sm:flex-row sm:items-start justify-between gap-3">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono text-cyan-400">
                        <span>project: {m.projectId}</span>
                        <span>·</span>
                        <span>source: {m.sourceType}</span>
                        <span>·</span>
                        <span className="tabular-nums">{new Date(m.updatedAt).toLocaleDateString()}</span>
                      </div>
                      <p className="text-sm text-slate-100">{m.content}</p>
                    </div>
                    <button
                      type="button"
                      onClick={async () => {
                        await platformClient.deleteMemory(m.memoryId);
                        setMemories(await platformClient.listMemories(memoryProjectFilter || undefined, memoryQuery || undefined));
                      }}
                      className="min-h-[44px] px-3 rounded-lg border border-slate-800 text-xs font-mono text-slate-400 hover:text-rose-400 self-start"
                    >
                      Delete
                    </button>
                  </div>
                ))}
                {memories.length === 0 && (
                  <p className="text-xs font-mono text-slate-500">No cloud memories stored for your account yet.</p>
                )}
              </div>
            </div>
          )}

          {section === 'TASKS' && (
            <div className="space-y-5 max-w-5xl">
              <h2 className="font-orbitron font-bold text-base text-white">CENTRAL TASKS & CHECKPOINTS</h2>
              <form onSubmit={handleCreateTask} className="rounded-xl border border-cyan-500/25 bg-[#06101f] p-4 space-y-3">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <input
                    type="text"
                    required
                    value={newTaskTitle}
                    onChange={(e) => setNewTaskTitle(e.target.value)}
                    placeholder="Task Title"
                    className="min-h-[44px] rounded-lg bg-black/60 border border-cyan-500/30 px-3 text-sm text-white"
                  />
                  <input
                    type="text"
                    required
                    value={newTaskObjective}
                    onChange={(e) => setNewTaskObjective(e.target.value)}
                    placeholder="Objective"
                    className="min-h-[44px] rounded-lg bg-black/60 border border-cyan-500/30 px-3 text-sm text-white"
                  />
                </div>
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                  <label className="flex items-center gap-2 text-xs font-mono text-slate-300 min-h-[44px]">
                    <input
                      type="checkbox"
                      checked={newTaskApproval}
                      onChange={(e) => setNewTaskApproval(e.target.checked)}
                    />
                    <span>Require explicit approval checkpoint</span>
                  </label>
                  <button
                    type="submit"
                    className="min-h-[44px] px-5 rounded-lg bg-cyan-500 hover:bg-cyan-400 text-slate-950 font-orbitron font-bold text-xs"
                  >
                    Create Task
                  </button>
                </div>
              </form>

              <div className="space-y-3">
                {tasks.map((t) => (
                  <div key={t.taskId} className="rounded-xl border border-slate-800 bg-[#06101f] p-4 space-y-3">
                    <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                      <div>
                        <div className="font-orbitron font-bold text-sm text-white">{t.title}</div>
                        <div className="text-xs font-mono text-slate-400">{t.objective}</div>
                      </div>
                      <span className="text-xs font-mono uppercase text-cyan-300">{t.status}</span>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {t.status === 'awaiting_approval' && (
                        <button
                          type="button"
                          onClick={async () => {
                            await platformClient.approveTask(t.taskId);
                            setTasks(await platformClient.listTasks());
                          }}
                          className="min-h-[44px] px-3 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-mono flex items-center gap-1.5"
                        >
                          <CheckCircle2 className="w-4 h-4" />
                          <span>Approve</span>
                        </button>
                      )}
                      {t.status !== 'completed' && t.status !== 'cancelled' && (
                        <button
                          type="button"
                          onClick={async () => {
                            await platformClient.cancelTask(t.taskId);
                            setTasks(await platformClient.listTasks());
                          }}
                          className="min-h-[44px] px-3 rounded-lg border border-rose-500/40 text-rose-300 text-xs font-mono flex items-center gap-1.5"
                        >
                          <XCircle className="w-4 h-4" />
                          <span>Cancel</span>
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {section === 'DOCUMENTS' && (
            <div className="space-y-5 max-w-5xl">
              <h2 className="font-orbitron font-bold text-base text-white">ISOLATED DOCUMENT & SCAFFOLD CENTER</h2>
              <form onSubmit={handleGenerateDocument} className="rounded-xl border border-cyan-500/25 bg-[#06101f] p-4 grid grid-cols-1 sm:grid-cols-12 gap-3">
                <input
                  type="text"
                  required
                  value={docTitle}
                  onChange={(e) => setDocTitle(e.target.value)}
                  placeholder="Document Title"
                  className="sm:col-span-4 min-h-[44px] rounded-lg bg-black/60 border border-cyan-500/30 px-3 text-sm text-white"
                />
                <input
                  type="text"
                  value={docSubtitle}
                  onChange={(e) => setDocSubtitle(e.target.value)}
                  placeholder="Subtitle / Summary"
                  className="sm:col-span-4 min-h-[44px] rounded-lg bg-black/60 border border-cyan-500/30 px-3 text-sm text-white"
                />
                <select
                  value={docFormat}
                  onChange={(e) => setDocFormat(e.target.value)}
                  className="sm:col-span-2 min-h-[44px] rounded-lg bg-black/60 border border-cyan-500/30 px-3 text-xs font-mono text-white"
                >
                  <option value="pdf">PDF</option>
                  <option value="docx">DOCX</option>
                  <option value="xlsx">XLSX</option>
                  <option value="pptx">PPTX</option>
                  <option value="csv">CSV</option>
                  <option value="html">HTML</option>
                  <option value="md">Markdown</option>
                  <option value="scaffold">App ZIP</option>
                </select>
                <button
                  type="submit"
                  className="sm:col-span-2 min-h-[44px] rounded-lg bg-cyan-500 hover:bg-cyan-400 text-slate-950 font-orbitron font-bold text-xs"
                >
                  Generate
                </button>
              </form>

              <div className="space-y-2.5">
                {documents.map((doc) => (
                  <div key={doc.fileId} className="rounded-xl border border-slate-800 bg-[#06101f] p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                    <div>
                      <div className="font-mono font-semibold text-sm text-white">{doc.filename}</div>
                      <div className="text-xs font-mono text-slate-400 tabular-nums">
                        {doc.format.toUpperCase()} · {doc.sizeBytes} bytes · {doc.engineUsed}
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => void handleDownloadDocument(doc)}
                        className="min-h-[44px] px-3 rounded-lg bg-cyan-500/20 border border-cyan-400/50 text-xs font-mono text-white flex items-center gap-1.5"
                      >
                        <Download className="w-4 h-4" />
                        <span>Download</span>
                      </button>
                      <button
                        type="button"
                        onClick={async () => {
                          await platformClient.deleteDocument(doc.fileId);
                          setDocuments(await platformClient.listDocuments());
                        }}
                        className="min-h-[44px] px-3 rounded-lg border border-slate-800 text-xs font-mono text-slate-400 hover:text-rose-400"
                      >
                        Delete
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {section === 'DEVICES' && (
            <div className="space-y-5 max-w-5xl">
              <div className="rounded-xl border border-cyan-500/25 bg-[#06101f] p-4 space-y-1">
                <h2 className="font-orbitron font-bold text-sm text-white">OPTIONAL COMPANION DEVICE ECOSYSTEM</h2>
                <p className="text-xs font-mono text-slate-400">
                  Web JARVIS works standalone with zero device pairing. Pair Windows, Android, or iOS companions only if you want remote sync.
                </p>
              </div>

              <form onSubmit={handlePairDevice} className="grid grid-cols-1 sm:grid-cols-12 gap-2.5">
                <input
                  type="text"
                  required
                  value={pairName}
                  onChange={(e) => setPairName(e.target.value)}
                  placeholder="Device Name (e.g. Pixel 9 Pro)"
                  className="sm:col-span-6 min-h-[44px] rounded-lg bg-[#06101f] border border-cyan-500/30 px-3 text-sm text-white"
                />
                <select
                  value={pairPlatform}
                  onChange={(e) => setPairPlatform(e.target.value)}
                  className="sm:col-span-3 min-h-[44px] rounded-lg bg-[#06101f] border border-cyan-500/30 px-3 text-xs font-mono text-white"
                >
                  <option value="android">Android</option>
                  <option value="ios">iOS</option>
                  <option value="windows">Windows Desktop</option>
                  <option value="tablet">Tablet</option>
                </select>
                <button
                  type="submit"
                  className="sm:col-span-3 min-h-[44px] rounded-lg bg-cyan-500 hover:bg-cyan-400 text-slate-950 font-orbitron font-bold text-xs"
                >
                  Start Pairing
                </button>
              </form>

              {pendingPair && (
                <form onSubmit={handleVerifyDevice} className="rounded-xl border border-emerald-500/40 bg-emerald-950/25 p-4 flex flex-col sm:flex-row items-center gap-3">
                  <div className="text-xs font-mono text-emerald-200 flex-1">
                    Pairing challenge issued: <strong className="tabular-nums">{pendingPair.pairingCode}</strong>
                  </div>
                  <input
                    type="text"
                    value={verifyCodeInput}
                    onChange={(e) => setVerifyCodeInput(e.target.value)}
                    className="min-h-[44px] rounded-lg bg-black/60 border border-emerald-400/50 px-3 text-xs font-mono text-white tabular-nums"
                  />
                  <button
                    type="submit"
                    className="min-h-[44px] px-4 rounded-lg bg-emerald-500 text-slate-950 font-orbitron font-bold text-xs"
                  >
                    Verify
                  </button>
                </form>
              )}

              <div className="space-y-2.5">
                {devices.map((d) => (
                  <div key={d.deviceId} className="rounded-xl border border-slate-800 bg-[#06101f] p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                    <div>
                      <div className="font-orbitron font-bold text-sm text-white">{d.deviceName}</div>
                      <div className="text-xs font-mono text-slate-400">
                        {d.platform} · status: {d.status} · v{d.version}
                      </div>
                    </div>
                    {!d.revoked && (
                      <button
                        type="button"
                        onClick={async () => {
                          await platformClient.revokeDevice(d.deviceId);
                          setDevices(await platformClient.listDevices());
                        }}
                        className="min-h-[44px] px-3 rounded-lg border border-rose-500/40 text-xs font-mono text-rose-300"
                      >
                        Revoke Access
                      </button>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}

          {section === 'ACCOUNT' && (
            <div className="space-y-6 max-w-4xl">
              <h2 className="font-orbitron font-bold text-base text-white">ACCOUNT, RETENTION & SECURITY</h2>

              {accountNotice && (
                <div className="rounded-lg border border-emerald-500/40 bg-emerald-950/30 p-3 text-xs font-mono text-emerald-200">
                  {accountNotice}
                </div>
              )}

              <div className="rounded-xl border border-slate-800 bg-[#06101f] p-4 space-y-4">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <label className="space-y-1 text-xs font-mono text-slate-300">
                    <span>Display Name</span>
                    <input
                      type="text"
                      value={profileName}
                      onChange={(e) => setProfileName(e.target.value)}
                      className="w-full min-h-[44px] rounded-lg bg-black/60 border border-cyan-500/30 px-3 text-sm text-white"
                    />
                  </label>
                  <label className="space-y-1 text-xs font-mono text-slate-300">
                    <span>Data Retention (Days)</span>
                    <input
                      type="number"
                      min={1}
                      max={3650}
                      value={retentionDays}
                      onChange={(e) => setRetentionDays(Number(e.target.value))}
                      className="w-full min-h-[44px] rounded-lg bg-black/60 border border-cyan-500/30 px-3 text-sm text-white tabular-nums"
                    />
                  </label>
                </div>
                <div className="flex flex-wrap gap-3">
                  <button
                    type="button"
                    onClick={async () => {
                      const res = await platformClient.updateProfile({ displayName: profileName, retentionDays });
                      setUser(res.user);
                      setAccountNotice('Profile and retention policy saved.');
                    }}
                    className="min-h-[44px] px-4 rounded-lg bg-cyan-500 text-slate-950 font-orbitron font-bold text-xs"
                  >
                    Save Profile
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      await platformClient.revokeAllSessions();
                      setUser(null);
                    }}
                    className="min-h-[44px] px-4 rounded-lg border border-amber-500/50 text-amber-200 font-mono text-xs flex items-center gap-1.5"
                  >
                    <Shield className="w-4 h-4" />
                    <span>Revoke All Sessions</span>
                  </button>
                </div>
              </div>

              <div className="rounded-xl border border-rose-500/30 bg-rose-950/20 p-4 space-y-3">
                <div className="font-orbitron font-bold text-xs text-rose-300">DELETE ACCOUNT & ALL CLOUD DATA</div>
                <div className="flex flex-col sm:flex-row gap-2.5">
                  <input
                    type="password"
                    value={deletePassword}
                    onChange={(e) => setDeletePassword(e.target.value)}
                    placeholder="Confirm password to permanently delete account"
                    className="flex-1 min-h-[44px] rounded-lg bg-black/60 border border-rose-500/40 px-3 text-sm text-white"
                  />
                  <button
                    type="button"
                    onClick={async () => {
                      await platformClient.deleteAccount(deletePassword);
                      setUser(null);
                    }}
                    className="min-h-[44px] px-4 rounded-lg bg-rose-600 hover:bg-rose-500 text-white font-orbitron font-bold text-xs"
                  >
                    Delete Account
                  </button>
                </div>
              </div>

              <div className="rounded-xl border border-slate-800 bg-[#06101f] p-4 space-y-3">
                <div className="flex items-center gap-2 font-orbitron font-bold text-xs text-white">
                  <Activity className="w-4 h-4 text-cyan-400" />
                  <span>RECENT SECURITY AUDIT LOGS</span>
                </div>
                <div className="space-y-1.5 max-h-60 overflow-y-auto text-xs font-mono">
                  {auditLogs.map((a) => (
                    <div key={a.auditId} className="flex items-center justify-between gap-2 py-1 border-b border-slate-800/80">
                      <span className="text-slate-200 truncate">{a.action} ({a.outcome})</span>
                      <span className="text-slate-500 tabular-nums shrink-0">
                        {new Date(a.createdAt).toLocaleTimeString()}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </main>
      </div>

      {/* Compact Mobile Bottom Navigation Bar (56px, <=15% total sticky chrome on mobile) */}
      <nav
        aria-label="Mobile Platform Navigation"
        className="md:hidden fixed bottom-0 inset-x-0 h-14 bg-[#050c17] border-t border-cyan-500/25 grid grid-cols-5 z-30"
      >
        {MOBILE_PRIMARY_NAV.map((item) => {
          const active = section === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setSection(item.id)}
              className={`min-h-[44px] flex flex-col items-center justify-center gap-0.5 text-[10px] font-mono ${
                active ? 'text-cyan-300 font-bold' : 'text-slate-400'
              }`}
            >
              {item.icon}
              <span>{item.label}</span>
            </button>
          );
        })}
      </nav>
    </div>
  );
};
