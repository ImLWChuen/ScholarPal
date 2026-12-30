import React, { useEffect, useMemo, useState } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Bell,
  Calendar,
  CheckCircle2,
  CheckSquare,
  ExternalLink,
  FileCheck2,
  FolderKanban,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldAlert,
  Trash2,
  X,
} from "lucide-react";
import { parseProfileApiError } from "../api/profiles";
import { ReadinessBar } from "../components/ReadinessBar";
import { ApplicationStatusBadge, FreshnessBadge, StageBadge } from "../components/StatusBadges";
import {
  Badge,
  Button,
  Card,
  HoldConfirmButton,
  Input,
  ModalPortal,
  useTabPillGlide,
} from "../components/ui";
import {
  useApplications,
  useDeleteApplication,
  useUpdateApplication,
} from "../features/applications/hooks";
import {
  useCreateTask,
  useDeleteTask,
  useTasks,
  useUpdateTask,
} from "../features/applications/taskHooks";
import { useAuth } from "../features/auth/AuthContext";
import {
  useCancelReminder,
  useCreateReminder,
  useReminders,
} from "../features/notifications/hooks";
import {
  useApplicationChecklist,
  useCreateChecklistItem,
  useDeleteChecklistItem,
  useSyncChecklistRequirements,
  useUpdateChecklistItem,
} from "../features/preparation/hooks";
import { useMyProfile } from "../features/profile/hooks";
import { ApplicationStage } from "../types";
import type { ApplicationRead } from "../types/api";
import {
  hasUnsyncedSupplementaryProfile,
  loadSupplementaryProfile,
  normalizeSupplementaryProfile,
  subscribeProfileMediaChanges,
} from "../utils/profileMedia";
import { sanitizeExternalPortalUrl } from "../utils/scholarshipCoverage";

const STAGES: ApplicationStage[] = [
  ApplicationStage.SAVED,
  ApplicationStage.PREPARING,
  ApplicationStage.SUBMITTED,
  ApplicationStage.INTERVIEW,
  ApplicationStage.OFFERED,
  ApplicationStage.UNSUCCESSFUL,
  ApplicationStage.WITHDRAWN,
];

type SortOption = "updated_desc" | "deadline_asc" | "deadline_desc";

const dateFormatter = new Intl.DateTimeFormat("en-MY", {
  timeZone: "Asia/Kuala_Lumpur",
  day: "numeric",
  month: "short",
  year: "numeric",
});

function formatDate(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return null;
  return dateFormatter.format(new Date(ms));
}

type ActiveWorkspaceTab = "board" | "checklists" | "tasks" | "reminders";

export const ApplicationsPage: React.FC = () => {
  const { hash } = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const { user, isAuthenticated } = useAuth();
  const { data: studentProfile } = useMyProfile(isAuthenticated);
  const {
    data: applications = [],
    isLoading,
    isError,
    error,
    refetch,
  } = useApplications();

  const [activeTab, setActiveTab] = useState<ActiveWorkspaceTab>(() =>
    hash === "#checklists"
      ? "checklists"
      : hash === "#tasks"
        ? "tasks"
        : hash === "#reminders"
          ? "reminders"
          : "board"
  );

  const [selectedAppId, setSelectedAppId] = useState<string>("");
  const [newTaskTitle, setNewTaskTitle] = useState("");
  const [newTaskDesc, setNewTaskDesc] = useState("");
  const [newTaskAppId, setNewTaskAppId] = useState("");
  const [newReminderAppId, setNewReminderAppId] = useState("");
  const [newReminderDays, setNewReminderDays] = useState("3");
  const [hubNotice, setHubNotice] = useState<string | null>(null);
  const [pendingDeleteApp, setPendingDeleteApp] = useState<ApplicationRead | null>(null);
  const tabGlide = useTabPillGlide(activeTab);

  const [cachedQualifications, setCachedQualifications] = useState(
    () => loadSupplementaryProfile(user?.id).academicQualifications
  );

  useEffect(() => {
    const sync = () =>
      setCachedQualifications(loadSupplementaryProfile(user?.id).academicQualifications);
    sync();
    return subscribeProfileMediaChanges(sync);
  }, [user?.id]);

  // Authoritatively prefer server-persisted supplementary_data from PostgreSQL when no local edits are pending
  const qualifications = useMemo(() => {
    if (user?.id && hasUnsyncedSupplementaryProfile(user.id)) {
      return cachedQualifications;
    }
    const rawServer = studentProfile?.supplementary_data;
    if (
      rawServer &&
      typeof rawServer === "object" &&
      Object.keys(rawServer as Record<string, unknown>).length > 0
    ) {
      return normalizeSupplementaryProfile(rawServer).academicQualifications;
    }
    return cachedQualifications;
  }, [studentProfile?.supplementary_data, cachedQualifications, user?.id]);

  useEffect(() => {
    if (hash === "#checklists") setActiveTab("checklists");
    else if (hash === "#tasks") setActiveTab("tasks");
    else if (hash === "#reminders") setActiveTab("reminders");
    else if (hash.startsWith("#application-")) setActiveTab("board");
  }, [hash]);

  useEffect(() => {
    if (applications.length > 0) {
      if (!selectedAppId || !applications.some((a) => a.id === selectedAppId)) {
        setSelectedAppId(applications[0].id);
      }
      if (!newTaskAppId || !applications.some((a) => a.id === newTaskAppId)) {
        setNewTaskAppId(applications[0].id);
      }
      if (!newReminderAppId || !applications.some((a) => a.id === newReminderAppId)) {
        setNewReminderAppId(applications[0].id);
      }
    }
  }, [applications, selectedAppId, newTaskAppId, newReminderAppId]);

  const updateApplicationMutation = useUpdateApplication();
  const deleteApplicationMutation = useDeleteApplication();

  // Checklists, Tasks & Reminders live queries & mutations
  const activeChecklistAppId = selectedAppId || applications[0]?.id || "";
  const { data: checklistData, isLoading: checklistLoading } = useApplicationChecklist(
    activeTab === "checklists" && activeChecklistAppId ? activeChecklistAppId : undefined
  );
  const toggleChecklistMutation = useUpdateChecklistItem(activeChecklistAppId);
  const createChecklistMutation = useCreateChecklistItem(activeChecklistAppId);
  const deleteChecklistMutation = useDeleteChecklistItem(activeChecklistAppId);
  const syncChecklistMutation = useSyncChecklistRequirements(activeChecklistAppId);

  const { data: allTasks = [], isLoading: tasksLoading } = useTasks(undefined, isAuthenticated);
  const createTaskMutation = useCreateTask();
  const updateTaskMutation = useUpdateTask();
  const deleteTaskMutation = useDeleteTask();

  const { data: pendingReminders = [], isLoading: pendingRemindersLoading } = useReminders(
    false,
    isAuthenticated
  );
  const { data: allRemindersHistory = [], isLoading: historyRemindersLoading } = useReminders(
    true,
    isAuthenticated && activeTab === "reminders"
  );
  const remindersLoading = pendingRemindersLoading || (activeTab === "reminders" && historyRemindersLoading);
  const reminders = useMemo(() => {
    const byId = new Map<string, (typeof pendingReminders)[number]>();
    for (const r of pendingReminders) byId.set(r.id, r);
    for (const r of allRemindersHistory) {
      if (!byId.has(r.id)) byId.set(r.id, r);
    }
    return Array.from(byId.values());
  }, [pendingReminders, allRemindersHistory]);
  const createReminderMutation = useCreateReminder();
  const cancelReminderMutation = useCancelReminder();

  // Search, filter & sort state (synced with ?stage= query param)
  const initialStageParam = searchParams.get("stage");
  const validInitialStage =
    initialStageParam && STAGES.includes(initialStageParam as ApplicationStage)
      ? initialStageParam
      : "ALL";
  const [searchQuery, setSearchQuery] = useState("");
  const [stageFilter, setStageFilter] = useState<string>(validInitialStage);
  const [sortBy, setSortBy] = useState<SortOption>("updated_desc");
  const [actionError, setActionError] = useState<string | null>(null);

  useEffect(() => {
    const param = searchParams.get("stage");
    if (param && STAGES.includes(param as ApplicationStage)) {
      setStageFilter(param);
      setActiveTab("board");
    }
  }, [searchParams]);

  // Rule 7 Official Portal Submission Confirmation Modal state
  const [pendingSubmitApp, setPendingSubmitApp] = useState<ApplicationRead | null>(null);
  const [submissionRefInput, setSubmissionRefInput] = useState("");
  const [submitModalError, setSubmitModalError] = useState<string | null>(null);

  useEffect(() => {
    if (hash && !isLoading) {
      document.getElementById(hash.slice(1))?.scrollIntoView({
        block: "center",
        inline: "nearest",
      });
    }
  }, [hash, isLoading, applications.length, activeTab]);

  useEffect(() => {
    if (!pendingDeleteApp && !pendingSubmitApp) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      if (pendingSubmitApp) {
        if (!updateApplicationMutation.isPending) {
          setPendingSubmitApp(null);
        }
      } else if (pendingDeleteApp && !deleteApplicationMutation.isPending) {
        setPendingDeleteApp(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    pendingDeleteApp,
    pendingSubmitApp,
    deleteApplicationMutation.isPending,
    updateApplicationMutation.isPending,
  ]);

  const filteredAndSorted = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const list = applications.filter((app) => {
      const title = (app.scholarship_title || app.scholarship_id).toLowerCase();
      const provider = (app.scholarship_provider || "").toLowerCase();
      const matchesSearch = !q || title.includes(q) || provider.includes(q);
      const matchesStage = stageFilter === "ALL" || app.stage === stageFilter;
      return matchesSearch && matchesStage;
    });

    list.sort((a, b) => {
      if (sortBy === "updated_desc") {
        return Date.parse(b.updated_at) - Date.parse(a.updated_at);
      }
      const aDead = a.scholarship_deadline ? Date.parse(a.scholarship_deadline) : Number.POSITIVE_INFINITY;
      const bDead = b.scholarship_deadline ? Date.parse(b.scholarship_deadline) : Number.POSITIVE_INFINITY;
      if (sortBy === "deadline_asc") {
        return aDead - bDead;
      }
      const aDesc = a.scholarship_deadline ? Date.parse(a.scholarship_deadline) : Number.NEGATIVE_INFINITY;
      const bDesc = b.scholarship_deadline ? Date.parse(b.scholarship_deadline) : Number.NEGATIVE_INFINITY;
      return bDesc - aDesc;
    });

    return list;
  }, [applications, searchQuery, stageFilter, sortBy]);

  const visibleStages =
    stageFilter === "ALL"
      ? STAGES
      : STAGES.filter((s) => s === stageFilter);

  const hasActiveFilters =
    searchQuery.trim() !== "" || stageFilter !== "ALL" || sortBy !== "updated_desc";

  const clearFilters = () => {
    setSearchQuery("");
    setStageFilter("ALL");
    setSortBy("updated_desc");
    if (searchParams.has("stage")) {
      setSearchParams({});
    }
  };

  const handleStageTransition = async (app: ApplicationRead, newStage: ApplicationStage) => {
    if (app.stage === newStage) return;
    setActionError(null);

    // Rule 7: Explicit confirmation dialog before moving to Submitted
    if (newStage === ApplicationStage.SUBMITTED) {
      setPendingSubmitApp(app);
      setSubmissionRefInput(app.submission_reference ?? "");
      setSubmitModalError(null);
      return;
    }

    try {
      await updateApplicationMutation.mutateAsync({
        id: app.id,
        payload: { stage: newStage },
      });
    } catch (err) {
      setActionError(parseProfileApiError(err).message);
    }
  };

  const handleConfirmPortalSubmission = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!pendingSubmitApp) return;
    setSubmitModalError(null);
    setActionError(null);

    try {
      await updateApplicationMutation.mutateAsync({
        id: pendingSubmitApp.id,
        payload: {
          stage: ApplicationStage.SUBMITTED,
          submitted_at: pendingSubmitApp.submitted_at || new Date().toISOString(),
          submission_reference: submissionRefInput.trim() || null,
        },
      });
      setPendingSubmitApp(null);
      setSubmissionRefInput("");
    } catch (err) {
      setSubmitModalError(parseProfileApiError(err).message);
    }
  };

  const handleDeleteApplication = (app: ApplicationRead) => {
    setActionError(null);
    setPendingDeleteApp(app);
  };

  const confirmDeleteApplication = async () => {
    if (!pendingDeleteApp) return;
    setActionError(null);
    try {
      await deleteApplicationMutation.mutateAsync(pendingDeleteApp.id);
      setPendingDeleteApp(null);
      setHubNotice("Application removed from your tracker.");
    } catch (err) {
      setActionError(parseProfileApiError(err).message);
      setPendingDeleteApp(null);
    }
  };

  const handleAddMissingChecklistDoc = async (requiredDocumentId: string, docName: string) => {
    if (!activeChecklistAppId) return;
    setActionError(null);
    setHubNotice(null);
    try {
      await createChecklistMutation.mutateAsync({
        required_document_id: requiredDocumentId,
        is_ready: false,
      });
      setHubNotice(`Added "${docName}" to your document checklist.`);
    } catch (err) {
      setActionError(parseProfileApiError(err).message);
    }
  };

  const handleAddTask = async (e: React.FormEvent) => {
    e.preventDefault();
    const title = newTaskTitle.trim();
    if (!title || !newTaskAppId) return;
    setActionError(null);
    setHubNotice(null);
    try {
      await createTaskMutation.mutateAsync({
        application_id: newTaskAppId,
        title,
        description: newTaskDesc.trim() || null,
        is_completed: false,
      });
      setNewTaskTitle("");
      setNewTaskDesc("");
      setHubNotice("Preparation task added.");
    } catch (err) {
      setActionError(parseProfileApiError(err).message);
    }
  };

  const handleAddReminder = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newReminderAppId) return;
    const days = Number(newReminderDays);
    if (!Number.isInteger(days) || days < 0 || days > 90) {
      setActionError("Days before deadline must be a whole number between 0 and 90.");
      return;
    }
    setActionError(null);
    setHubNotice(null);
    try {
      await createReminderMutation.mutateAsync({
        application_id: newReminderAppId,
        days_before: days,
      });
      setHubNotice(`Scheduled in-app reminder (${days === 0 ? "on deadline day" : `${days} days before deadline`}).`);
    } catch (err) {
      setActionError(parseProfileApiError(err).message);
    }
  };

  if (isLoading) {
    return (
      <div className="auth-loading-state" role="status" aria-live="polite">
        <div className="loading-spinner" />
        <p>Loading your tracked applications...</p>
      </div>
    );
  }

  if (isError) {
    return (
      <div className="page-applications">
        <div className="alert-banner danger-banner" role="alert">
          <AlertCircle size={18} />
          <span>Failed to load applications: {parseProfileApiError(error).message}</span>
          <Button type="button" variant="outline" size="sm" onClick={() => refetch()}>
            <RotateCcw size={14} style={{ marginRight: 6 }} /> Retry
          </Button>
        </div>
      </div>
    );
  }

  return (
    <div className="page-applications">
      <div className="page-header-row">
        <div>
          <h2>Application Lifecycle Board</h2>
          <p className="page-subtitle">
            Manage your scholarship application milestones across the 7 lifecycle stages.
          </p>
        </div>
        <div>
          <Link to="/scholarships">
            <Button size="sm">
              <Plus size={14} style={{ marginRight: 6 }} /> Track Another Scholarship
            </Button>
          </Link>
        </div>
      </div>

      {/* Official Portal Submission Boundary Banner */}
      <div className="alert-banner info-banner">
        <ShieldAlert size={20} className="alert-icon" />
        <div className="alert-content">
          <strong>Official Portal Submission Notice:</strong>
          <p>
            ScholarPal helps you organize requirements, documents, tasks, and deadlines. Always
            submit your final application directly on the sponsor&apos;s official portal, then mark
            it as <strong>Submitted</strong> here with your confirmation reference.
          </p>
        </div>
      </div>

      {/* Sub-navigation Tabs for Board / Documents / Tasks / Reminders */}
      <div
        ref={tabGlide.containerRef}
        className={`lg-subtabs sp-glide-tabs ${tabGlide.visible ? "has-glide-pill" : ""}`}
        role="tablist"
        aria-label="Application workspace views"
      >
        <span
          className={`sp-glide-pill ${tabGlide.visible ? "is-visible" : ""} ${tabGlide.ready ? "is-ready" : ""}`}
          style={tabGlide.pillStyle}
          aria-hidden="true"
        />
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "board"}
          className={`lg-subtab ${activeTab === "board" ? "active" : ""}`}
          onClick={() => setActiveTab("board")}
        >
          <FolderKanban size={15} aria-hidden="true" />
          Lifecycle Board ({applications.length})
        </button>
        <button
          id="checklists"
          type="button"
          role="tab"
          aria-selected={activeTab === "checklists"}
          className={`lg-subtab ${activeTab === "checklists" ? "active" : ""}`}
          onClick={() => setActiveTab("checklists")}
        >
          <FileCheck2 size={15} aria-hidden="true" />
          Document Checklists
        </button>
        <button
          id="tasks"
          type="button"
          role="tab"
          aria-selected={activeTab === "tasks"}
          className={`lg-subtab ${activeTab === "tasks" ? "active" : ""}`}
          onClick={() => setActiveTab("tasks")}
        >
          <CheckSquare size={15} aria-hidden="true" />
          Preparation Tasks ({allTasks.filter((t) => !t.is_completed).length})
        </button>
        <button
          id="reminders"
          type="button"
          role="tab"
          aria-selected={activeTab === "reminders"}
          className={`lg-subtab ${activeTab === "reminders" ? "active" : ""}`}
          onClick={() => setActiveTab("reminders")}
        >
          <Bell size={15} aria-hidden="true" />
          Deadline Reminders ({reminders.filter((r) => !r.is_sent).length})
        </button>
      </div>

      {hubNotice && (
        <div className="alert-banner info-banner" role="status">
          <CheckCircle2 size={16} />
          <span>{hubNotice}</span>
        </div>
      )}

      {actionError && (
        <div className="alert-banner danger-banner" role="alert">
          <AlertCircle size={18} />
          <span>{actionError}</span>
        </div>
      )}

      {activeTab === "checklists" && (
        <Card
          title="Document Preparation Checklists"
          subtitle="Track required and custom documents for each scholarship without needing to upload sensitive files."
        >
          {applications.length === 0 ? (
            <p className="text-muted">
              No tracked applications yet.{" "}
              <Link to="/scholarships" className="portal-link">
                Browse scholarships
              </Link>{" "}
              and save one to generate its document checklist.
            </p>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
              <div style={{ display: "flex", flexWrap: "wrap", gap: "0.75rem", alignItems: "flex-end" }}>
                <div style={{ flex: "1 1 260px" }}>
                  <label htmlFor="checklist-app-select" className="input-label">
                    Select Tracked Application
                  </label>
                  <select
                    id="checklist-app-select"
                    className="input-field"
                    value={activeChecklistAppId ?? ""}
                    onChange={(e) => setSelectedAppId(e.target.value)}
                  >
                    {applications.map((app) => (
                      <option key={app.id} value={app.id}>
                        {app.scholarship_title || app.scholarship_id} ({app.stage})
                      </option>
                    ))}
                  </select>
                </div>
                {checklistData?.has_version_updates && (
                  <Button
                    type="button"
                    size="sm"
                    variant="primary"
                    disabled={syncChecklistMutation.isPending}
                    onClick={() =>
                      syncChecklistMutation.mutate(undefined, {
                        onSuccess: () => setHubNotice("Checklist synced with latest approved requirements."),
                        onError: (err: unknown) => setActionError(parseProfileApiError(err).message),
                      })
                    }
                  >
                    <RefreshCw size={14} style={{ marginRight: 5 }} />
                    Sync New Requirements
                  </Button>
                )}
              </div>

              {checklistLoading ? (
                <p className="text-muted">Loading checklist…</p>
              ) : checklistData ? (
                <>
                  <ReadinessBar readiness={checklistData.readiness} />
                  {checklistData.items.length === 0 ? (
                    <p className="text-muted text-sm">
                      No required documents are recorded on the latest approved version for this
                      scholarship yet. Use the Preparation Tasks tab to track personal to-dos.
                    </p>
                  ) : (
                    <div className="lg-item-list">
                      {checklistData.items.map((item) => {
                        const ready = Boolean(item.is_ready);
                        const canDelete = item.is_current_version === false || item.is_mandatory === false;
                        return (
                          <div key={item.id} className={`lg-task-row ${ready ? "is-done" : ""}`}>
                            <label className="lg-task-check">
                              <input
                                type="checkbox"
                                checked={ready}
                                disabled={toggleChecklistMutation.isPending}
                                onChange={(e) =>
                                  toggleChecklistMutation.mutate({
                                    itemId: item.id,
                                    payload: { is_ready: e.target.checked },
                                  })
                                }
                              />
                              <div>
                                <strong>{item.document_name || "Required Document"}</strong>
                                <div className="text-muted text-sm">
                                  {item.is_mandatory === false ? "Optional" : "Mandatory"}
                                  {item.is_current_version === false ? " · Superseded version" : ""}
                                  {item.format_instructions ? ` · ${item.format_instructions}` : ""}
                                  {item.notes ? ` · Note: ${item.notes}` : ""}
                                </div>
                              </div>
                            </label>
                            <div style={{ display: "flex", alignItems: "center", gap: "0.4rem" }}>
                              <Badge variant={ready ? "success" : "neutral"}>
                                {ready ? "Ready" : "Pending"}
                              </Badge>
                              {canDelete && (
                                <button
                                  type="button"
                                  className="lg-collapse-btn"
                                  title="Remove optional or superseded item"
                                  aria-label={`Remove ${item.document_name || "document item"}`}
                                  onClick={() => deleteChecklistMutation.mutate(item.id)}
                                >
                                  <Trash2 size={13} />
                                </button>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}

                  {checklistData.missing_documents && checklistData.missing_documents.length > 0 && (
                    <div style={{ marginTop: "0.5rem" }}>
                      <p className="text-muted text-sm" style={{ marginBottom: "0.5rem", fontWeight: 600 }}>
                        Unadded / Newly Approved Requirements ({checklistData.missing_documents.length})
                      </p>
                      <div className="lg-item-list">
                        {checklistData.missing_documents.map((doc) => (
                          <div key={doc.required_document_id} className="lg-task-row">
                            <div>
                              <strong>{doc.name}</strong>
                              <div className="text-muted text-sm">
                                {doc.is_mandatory ? "Mandatory" : "Optional"}
                                {doc.format_instructions ? ` · ${doc.format_instructions}` : ""}
                              </div>
                            </div>
                            <Button
                              type="button"
                              size="sm"
                              variant="outline"
                              disabled={createChecklistMutation.isPending}
                              onClick={() =>
                                handleAddMissingChecklistDoc(doc.required_document_id, doc.name)
                              }
                            >
                              <Plus size={14} style={{ marginRight: 5 }} /> Add to Checklist
                            </Button>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {(() => {
                    const selectedApp = applications.find((a) => a.id === activeChecklistAppId);
                    return selectedApp ? (
                      <div style={{ display: "flex", justifyContent: "flex-end" }}>
                        <Link
                          to={`/scholarships/${selectedApp.scholarship_id}#checklist`}
                          className="portal-link"
                        >
                          Edit document notes &amp; file references on scholarship page{" "}
                          <ArrowRight size={13} />
                        </Link>
                      </div>
                    ) : null;
                  })()}
                </>
              ) : null}
            </div>
          )}
        </Card>
      )}

      {activeTab === "tasks" && (
        <Card
          title="Application Preparation Tasks"
          subtitle="Includes automated reassessment tasks created when scholarship requirements or your profile change, plus your own to-dos."
        >
          {applications.length === 0 ? (
            <p className="text-muted">Save a scholarship application first to manage preparation tasks.</p>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
              <form
                onSubmit={handleAddTask}
                style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))", gap: "0.65rem", alignItems: "flex-end" }}
              >
                <div>
                  <label htmlFor="task-app-select" className="input-label">
                    Application
                  </label>
                  <select
                    id="task-app-select"
                    className="input-field"
                    value={newTaskAppId}
                    onChange={(e) => setNewTaskAppId(e.target.value)}
                  >
                    {applications.map((app) => (
                      <option key={app.id} value={app.id}>
                        {app.scholarship_title || app.scholarship_id}
                      </option>
                    ))}
                  </select>
                </div>
                <Input
                  label="Task Title"
                  placeholder="e.g. Request referee letter"
                  value={newTaskTitle}
                  onChange={(e) => setNewTaskTitle(e.target.value)}
                />
                <Input
                  label="Notes (Optional)"
                  placeholder="Details or follow-up"
                  value={newTaskDesc}
                  onChange={(e) => setNewTaskDesc(e.target.value)}
                />
                <Button
                  type="submit"
                  size="sm"
                  disabled={!newTaskTitle.trim() || createTaskMutation.isPending}
                >
                  <Plus size={14} style={{ marginRight: 5 }} /> Add Task
                </Button>
              </form>

              {tasksLoading ? (
                <p className="text-muted">Loading preparation tasks…</p>
              ) : allTasks.length === 0 ? (
                <p className="text-muted text-sm">
                  No preparation tasks yet. Add one above, or tasks will automatically appear here
                  when confirmed profile changes or scholarship updates affect your saved applications.
                </p>
              ) : (
                <div className="lg-item-list">
                  {allTasks.map((task) => {
                    const app = applications.find((a) => a.id === task.application_id);
                    const done = Boolean(task.is_completed);
                    return (
                      <div key={task.id} className={`lg-task-row ${done ? "is-done" : ""}`}>
                        <label className="lg-task-check">
                          <input
                            type="checkbox"
                            checked={done}
                            disabled={updateTaskMutation.isPending}
                            onChange={(e) =>
                              updateTaskMutation.mutate({
                                taskId: task.id,
                                payload: { is_completed: e.target.checked },
                              })
                            }
                          />
                          <div>
                            <strong style={{ textDecoration: done ? "line-through" : "none" }}>
                              {task.title}
                            </strong>
                            {app && (
                              <div className="text-muted text-sm">
                                {app.scholarship_title || app.scholarship_id}
                              </div>
                            )}
                            {task.description && (
                              <p className="text-muted text-sm" style={{ margin: "0.2rem 0 0" }}>
                                {task.description}
                              </p>
                            )}
                          </div>
                        </label>
                        <div style={{ display: "flex", alignItems: "center", gap: "0.45rem" }}>
                          {task.task_key?.startsWith("reassess:") && (
                            <Badge variant="warning">Reassessment</Badge>
                          )}
                          <button
                            type="button"
                            className="lg-collapse-btn"
                            title="Delete task"
                            aria-label={`Delete task ${task.title}`}
                            onClick={() => deleteTaskMutation.mutate(task.id)}
                          >
                            <Trash2 size={13} />
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </Card>
      )}

      {activeTab === "reminders" && (
        <Card
          title="In-App Deadline & Interview Reminders"
          subtitle="Schedule reminders ahead of scholarship deadlines so notifications appear automatically in your workspace."
        >
          <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
            {applications.length > 0 && (
              <form
                onSubmit={handleAddReminder}
                style={{ display: "flex", flexWrap: "wrap", gap: "0.65rem", alignItems: "flex-end" }}
              >
                <div style={{ flex: "1 1 240px" }}>
                  <label htmlFor="reminder-app-select" className="input-label">
                    Tracked Application
                  </label>
                  <select
                    id="reminder-app-select"
                    className="input-field"
                    value={newReminderAppId}
                    onChange={(e) => setNewReminderAppId(e.target.value)}
                  >
                    {applications.map((app) => (
                      <option key={app.id} value={app.id}>
                        {app.scholarship_title || app.scholarship_id}
                        {app.scholarship_deadline
                          ? ` · Closes ${formatDate(app.scholarship_deadline) ?? "TBA"}`
                          : " · Deadline TBA"}
                      </option>
                    ))}
                  </select>
                </div>
                <div style={{ width: 170 }}>
                  <label htmlFor="reminder-days-select" className="input-label">
                    Notify Before Deadline
                  </label>
                  <select
                    id="reminder-days-select"
                    className="input-field"
                    value={newReminderDays}
                    onChange={(e) => setNewReminderDays(e.target.value)}
                  >
                    <option value="14">14 days before</option>
                    <option value="7">7 days before</option>
                    <option value="3">3 days before</option>
                    <option value="1">1 day before</option>
                    <option value="0">On deadline day</option>
                  </select>
                </div>
                <Button type="submit" size="sm" disabled={createReminderMutation.isPending}>
                  <Bell size={14} style={{ marginRight: 5 }} /> Schedule Reminder
                </Button>
              </form>
            )}

            {remindersLoading ? (
              <p className="text-muted">Loading reminders…</p>
            ) : reminders.length === 0 ? (
              <p className="text-muted text-sm">
                No reminders scheduled yet. Select a tracked application with a recorded deadline
                above to add one.
              </p>
            ) : (
              <div className="lg-item-list">
                {reminders.map((rem) => (
                  <div key={rem.id} className={`lg-reminder-row ${rem.is_sent ? "is-done" : ""}`}>
                    <div>
                      <strong>{rem.message}</strong>
                      <div className="text-muted text-sm">
                        Scheduled: {formatDate(rem.remind_at) ?? rem.remind_at} ·{" "}
                        {rem.is_sent ? "Delivered" : "Pending"}
                      </div>
                    </div>
                    <div style={{ display: "flex", alignItems: "center", gap: "0.45rem" }}>
                      <Badge variant={rem.is_sent ? "success" : "info"}>
                        {rem.is_sent ? "Sent" : "Scheduled"}
                      </Badge>
                      {!rem.is_sent && (
                        <button
                          type="button"
                          className="lg-collapse-btn"
                          title="Cancel reminder"
                          aria-label="Cancel reminder"
                          onClick={() => cancelReminderMutation.mutate(rem.id)}
                        >
                          <Trash2 size={13} />
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </Card>
      )}

      {activeTab === "board" && (
        <>

      {/* Search, Filter & Sort Controls */}
      <div
        className="applications-toolbar"
        style={{
          display: "flex",
          gap: "0.75rem",
          flexWrap: "wrap",
          alignItems: "center",
          marginBottom: "1.25rem",
        }}
      >
        <div style={{ position: "relative", flex: "1 1 240px", minWidth: 200 }}>
          <Search
            size={15}
            aria-hidden="true"
            style={{
              position: "absolute",
              left: 12,
              top: "50%",
              transform: "translateY(-50%)",
              color: "#5C574E",
            }}
          />
          <Input
            type="search"
            aria-label="Search applications by scholarship name"
            placeholder="Search by scholarship title or provider..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            style={{ paddingLeft: "2.1rem" }}
          />
        </div>

        <select
          aria-label="Filter by stage"
          className="form-select"
          style={{ width: "auto", minWidth: 160 }}
          value={stageFilter}
          onChange={(e) => setStageFilter(e.target.value)}
        >
          <option value="ALL">All Stages ({applications.length})</option>
          {STAGES.map((stage) => (
            <option key={stage} value={stage}>
              {stage}
            </option>
          ))}
        </select>

        <select
          aria-label="Sort applications"
          className="form-select"
          style={{ width: "auto", minWidth: 185 }}
          value={sortBy}
          onChange={(e) => setSortBy(e.target.value as SortOption)}
        >
          <option value="updated_desc">Sort: Recently Updated</option>
          <option value="deadline_asc">Sort: Nearest Deadline</option>
          <option value="deadline_desc">Sort: Latest Deadline</option>
        </select>

        {hasActiveFilters && (
          <Button type="button" variant="outline" size="sm" onClick={clearFilters}>
            <X size={14} style={{ marginRight: 4 }} /> Clear Filters
          </Button>
        )}
      </div>

      {/* Empty States */}
      {applications.length === 0 ? (
        <div
          className="alert-banner info-banner"
          style={{ justifyContent: "space-between", alignItems: "center" }}
        >
          <div>
            <strong>No tracked applications yet.</strong>
            <p style={{ margin: "0.25rem 0 0" }}>
              Browse scholarships and click &ldquo;Track Application&rdquo; to start preparing your
              documents and milestones.
            </p>
          </div>
          <Link to="/scholarships">
            <Button size="sm">Explore Scholarships</Button>
          </Link>
        </div>
      ) : filteredAndSorted.length === 0 ? (
        <div
          className="alert-banner info-banner"
          style={{ justifyContent: "space-between", alignItems: "center" }}
        >
          <div>
            <strong>No applications match your current filters.</strong>
          </div>
          <Button type="button" variant="outline" size="sm" onClick={clearFilters}>
            Clear Filters
          </Button>
        </div>
      ) : (
        /* 7-Stage Kanban Board */
        <div className="kanban-board-scroll">
          <div className="kanban-board">
            {visibleStages.map((stage) => {
              const stageApps = filteredAndSorted.filter((a) => a.stage === stage);

              return (
                <div key={stage} className={`kanban-column stage-${stage.toLowerCase()}`}>
                  <div className="kanban-column-header">
                    <div className="col-header-title">
                      <span className="col-name">{stage}</span>
                      <span className="col-count">{stageApps.length}</span>
                    </div>
                  </div>

                  <div className="kanban-cards-list">
                    {stageApps.length === 0 ? (
                      <div className="kanban-empty-slot">No applications</div>
                    ) : (
                      stageApps.map((app) => {
                        const appStage = app.stage ?? ApplicationStage.SAVED;
                        const currentStageIndex = STAGES.indexOf(appStage);
                        const deadlineLabel = formatDate(app.scholarship_deadline);
                        const updatedLabel = formatDate(app.updated_at);

                        return (
                          <div key={app.id} id={`application-${app.id}`} className="kanban-card">
                            <div
                              style={{
                                display: "flex",
                                justifyContent: "space-between",
                                alignItems: "flex-start",
                                gap: "0.5rem",
                              }}
                            >
                              <div className="card-sponsor">
                                {app.scholarship_provider || "Provider unavailable"}
                              </div>
                              <button
                                type="button"
                                className="btn-icon danger"
                                title="Delete application"
                                aria-label={`Delete ${app.scholarship_title || app.scholarship_id}`}
                                onClick={() => handleDeleteApplication(app)}
                                disabled={deleteApplicationMutation.isPending}
                              >
                                <Trash2 size={14} />
                              </button>
                            </div>

                            <h4 className="card-sch-title">
                              <Link to={`/scholarships/${app.scholarship_id}`}>
                                {app.scholarship_title || app.scholarship_id}
                              </Link>
                            </h4>

                            <div
                              style={{
                                display: "flex",
                                alignItems: "center",
                                gap: "0.4rem",
                                flexWrap: "wrap",
                                marginBottom: "0.5rem",
                              }}
                            >
                              <StageBadge stage={appStage} />
                              <span className="card-cycle-badge" style={{ marginBottom: 0 }}>
                                {app.application_cycle
                                  ? `Cycle: ${app.application_cycle}`
                                  : "Cycle unknown"}
                              </span>
                            </div>

                            {(app.scholarship_application_status === "closed" ||
                              app.scholarship_application_status === "rolling" ||
                              app.scholarship_application_status === "unknown" ||
                              app.scholarship_freshness_status === "uncertain" ||
                              app.scholarship_freshness === "uncertain") && (
                              <div
                                style={{
                                  display: "flex",
                                  flexWrap: "wrap",
                                  gap: "0.3rem",
                                  marginBottom: "0.45rem",
                                }}
                              >
                                {app.scholarship_application_status && (
                                  <ApplicationStatusBadge status={app.scholarship_application_status} />
                                )}
                                {(app.scholarship_freshness_status === "uncertain" ||
                                  app.scholarship_freshness === "uncertain") && (
                                  <FreshnessBadge status="uncertain" />
                                )}
                              </div>
                            )}

                            <div
                              style={{
                                fontSize: "0.8rem",
                                color: "#4E493F",
                                display: "flex",
                                flexDirection: "column",
                                gap: "0.2rem",
                                marginBottom: "0.6rem",
                              }}
                            >
                              <span>
                                <Calendar
                                  size={12}
                                  style={{ verticalAlign: "-1px", marginRight: 4 }}
                                />
                                Deadline:{" "}
                                <strong>
                                  {deadlineLabel ||
                                    (app.scholarship_deadline_type === "rolling"
                                      ? "Rolling"
                                      : "Unknown deadline")}
                                </strong>
                              </span>
                              {updatedLabel && <span>Updated: {updatedLabel}</span>}
                            </div>

                            {/* Authoritative Backend Document Readiness Bar */}
                            <div className="card-readiness-wrapper">
                              <ReadinessBar readiness={app.readiness ?? null} compact={true} />
                            </div>

                            {/* Applicant Academic Qualifications Summary */}
                            {(qualifications.length > 0 || studentProfile?.study_level) && (
                              <div className="lg-app-qual-strip">
                                <span className="lg-app-qual-heading">
                                  Applicant Qualifications
                                </span>
                                <div className="lg-app-qual-chips">
                                  {qualifications.length > 0 ? (
                                    qualifications.map((q) => (
                                      <span
                                        key={q.id}
                                        className={`lg-app-qual-chip ${
                                          q.status === "Ongoing" ? "is-ongoing" : ""
                                        }`}
                                      >
                                        <span>
                                          {q.status === "Ongoing"
                                            ? `Ongoing: ${q.level}`
                                            : `${q.level} (${q.status})`}
                                        </span>
                                        {q.program && <span>· {q.program}</span>}
                                      </span>
                                    ))
                                  ) : (
                                    <span className="lg-app-qual-chip is-ongoing">
                                      Ongoing: {studentProfile?.study_level}
                                      {studentProfile?.field_of_study
                                        ? ` · ${studentProfile.field_of_study}`
                                        : ""}
                                    </span>
                                  )}
                                </div>
                              </div>
                            )}

                            {/* Portal Submission Reference Tag */}
                            {app.submission_reference && (
                              <div className="card-ref-badge">
                                <span>Ref: </span>
                                <code>{app.submission_reference}</code>
                              </div>
                            )}

                            {/* Interactive Stage Transition Controls */}
                            <div className="card-stage-controls">
                              <div className="stage-select-wrapper">
                                <label
                                  htmlFor={`stage-select-${app.id}`}
                                  className="stage-select-label"
                                >
                                  Move stage:
                                </label>
                                <select
                                  id={`stage-select-${app.id}`}
                                  className="stage-select"
                                  value={appStage}
                                  disabled={updateApplicationMutation.isPending}
                                  onChange={(e) =>
                                    handleStageTransition(app, e.target.value as ApplicationStage)
                                  }
                                >
                                  {STAGES.map((s) => (
                                    <option key={s} value={s}>
                                      {s}
                                    </option>
                                  ))}
                                </select>
                              </div>

                              <div className="card-quick-arrows">
                                {currentStageIndex > 0 && (
                                  <button
                                    type="button"
                                    className="btn-arrow"
                                    disabled={updateApplicationMutation.isPending}
                                    title={`Move back to ${STAGES[currentStageIndex - 1]}`}
                                    onClick={() =>
                                      handleStageTransition(app, STAGES[currentStageIndex - 1])
                                    }
                                  >
                                    <ArrowLeft size={12} />
                                  </button>
                                )}
                                {currentStageIndex < STAGES.length - 1 && (
                                  <button
                                    type="button"
                                    className="btn-arrow"
                                    disabled={updateApplicationMutation.isPending}
                                    title={`Advance to ${STAGES[currentStageIndex + 1]}`}
                                    onClick={() =>
                                      handleStageTransition(app, STAGES[currentStageIndex + 1])
                                    }
                                  >
                                    <ArrowRight size={12} />
                                  </button>
                                )}
                              </div>
                            </div>

                            <div className="card-bottom-links">
                              <Link
                                to={`/scholarships/${app.scholarship_id}#checklist`}
                                className="card-detail-link"
                              >
                                Checklist &amp; Details ↗
                              </Link>
                              {app.stage === ApplicationStage.INTERVIEW && (
                                <Link to="/interviews" className="card-interview-link">
                                  Interview Prep
                                </Link>
                              )}
                            </div>
                          </div>
                        );
                      })
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
        </>
      )}

      {/* Inline Delete Confirmation Modal */}
      {pendingDeleteApp && (
        <ModalPortal>
        <div
          className="lg-modal-backdrop"
          role="presentation"
          onClick={() => setPendingDeleteApp(null)}
        >
          <div
            className="lg-modal-card"
            role="dialog"
            aria-modal="true"
            aria-labelledby="delete-app-title"
            style={{ maxWidth: 440 }}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="lg-modal-header">
              <h3 id="delete-app-title">Remove Tracked Application?</h3>
              <button
                type="button"
                className="lg-collapse-btn"
                onClick={() => setPendingDeleteApp(null)}
                aria-label="Close confirmation"
              >
                <X size={16} />
              </button>
            </div>
            <p className="text-muted" style={{ margin: 0 }}>
              Remove{" "}
              <strong>
                {pendingDeleteApp.scholarship_title || pendingDeleteApp.scholarship_id}
              </strong>{" "}
              from your tracked applications? Associated checklists and reminders for this entry will
              also be removed.
            </p>
            <div className="lg-modal-actions">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setPendingDeleteApp(null)}
              >
                Cancel
              </Button>
              <HoldConfirmButton
                holdLabel="Hold to Remove"
                loadingLabel="Removing..."
                loading={deleteApplicationMutation.isPending}
                onConfirm={() => void confirmDeleteApplication()}
              />
            </div>
          </div>
        </div>
        </ModalPortal>
      )}

      {/* Official Portal Submission Confirmation Modal */}
      {pendingSubmitApp && (
        <ModalPortal>
        <div
          className="lg-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="rule7-submit-title"
        >
          <div className="lg-modal-card" style={{ maxWidth: 540 }}>
            <div className="lg-modal-header">
              <h3 id="rule7-submit-title" style={{ margin: 0 }}>
                Confirm Official Portal Submission
              </h3>
              <button
                type="button"
                className="lg-collapse-btn"
                aria-label="Close confirmation dialog"
                onClick={() => setPendingSubmitApp(null)}
              >
                <X size={18} />
              </button>
            </div>

            <form onSubmit={handleConfirmPortalSubmission} style={{ display: "flex", flexDirection: "column", gap: "0.85rem" }}>
              <div>
                <p style={{ marginTop: 0 }}>
                  You are marking{" "}
                  <strong>
                    {pendingSubmitApp.scholarship_title || pendingSubmitApp.scholarship_id}
                  </strong>{" "}
                  as <strong>Submitted</strong>.
                </p>

                <div className="alert-banner info-banner" style={{ marginBottom: "1rem" }}>
                  <ShieldAlert size={18} className="alert-icon" />
                  <div className="alert-content">
                    <strong>Submission Reminder:</strong> ScholarPal does not submit applications on
                    your behalf. Please confirm only after you have completed your submission on the
                    scholarship provider&apos;s official portal.
                  </div>
                </div>

                {(() => {
                  const safePortalUrl = sanitizeExternalPortalUrl(
                    pendingSubmitApp.official_portal_url
                  );
                  return safePortalUrl ? (
                    <p style={{ marginBottom: "1rem" }}>
                      <a
                        href={safePortalUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="signin-register-link"
                      >
                        Open Official Provider Portal{" "}
                        <ExternalLink size={13} style={{ verticalAlign: "-1px" }} />
                      </a>
                    </p>
                  ) : null;
                })()}

                <div className="form-group" style={{ marginBottom: 0 }}>
                  <label htmlFor="portal-submission-ref" className="form-label">
                    Portal Submission Reference (Optional)
                  </label>
                  <Input
                    id="portal-submission-ref"
                    value={submissionRefInput}
                    onChange={(e) => setSubmissionRefInput(e.target.value)}
                    placeholder="e.g. YK-2026-88412"
                  />
                  <span className="form-help">
                    Record the confirmation number from the official portal for your reference.
                  </span>
                </div>

                {submitModalError && (
                  <div
                    className="alert-banner danger-banner"
                    role="alert"
                    style={{ marginTop: "0.75rem" }}
                  >
                    <AlertCircle size={16} />
                    <span>{submitModalError}</span>
                  </div>
                )}
              </div>

              <div className="lg-modal-actions">
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setPendingSubmitApp(null)}
                  disabled={updateApplicationMutation.isPending}
                >
                  Cancel
                </Button>
                <Button
                  type="submit"
                  loading={updateApplicationMutation.isPending}
                  loadingLabel="Saving..."
                  progressStatus={
                    submitModalError
                      ? "error"
                      : updateApplicationMutation.isPending
                        ? "loading"
                        : "idle"
                  }
                >
                  Confirm I Submitted on Official Portal
                </Button>
              </div>
            </form>
          </div>
        </div>
        </ModalPortal>
      )}
    </div>
  );
};
