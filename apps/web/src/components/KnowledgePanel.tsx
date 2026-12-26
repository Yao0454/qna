import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { DragEvent } from "react";
import {
  BookOpen,
  Check,
  Database,
  FileText,
  Layers,
  RefreshCw,
  Upload,
  X,
} from "lucide-react";
import {
  fetchKnowledgeJob,
  fetchKnowledgeStatus,
  formatBytes,
  isActiveJob,
  statusLabel,
  uploadKnowledgeFile,
  validateKnowledgeFile,
  KnowledgeUnavailableError,
} from "../knowledge-api";
import type {
  JobStatus,
  KnowledgeJob,
  KnowledgeStatus,
} from "../knowledge-api";
import "../knowledge.css";

interface LocalJob extends KnowledgeJob {
  clientKey: string;
}

function toLocalJob(job: KnowledgeJob): LocalJob {
  return {
    ...job,
    clientKey: job.jobId || `local-${Math.random().toString(36).slice(2, 10)}`,
  };
}

function formatDate(iso?: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getMonth() + 1}月${d.getDate()}日`;
}

function extBadge(name: string): string {
  const lower = name.toLowerCase();
  if (lower.endsWith(".docx")) return "DOCX";
  if (lower.endsWith(".html") || lower.endsWith(".htm")) return "HTML";
  return "PDF";
}

export default function KnowledgePanel() {
  const [status, setStatus] = useState<KnowledgeStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [unavailableMsg, setUnavailableMsg] = useState("");
  const [loadError, setLoadError] = useState("");
  const [localJobs, setLocalJobs] = useState<LocalJob[]>([]);
  const [dragOver, setDragOver] = useState(false);

  const fileInput = useRef<HTMLInputElement>(null);
  const alive = useRef(true);
  const uploadAborters = useRef(new Map<string, AbortController>());
  const knownDone = useRef<Set<string>>(new Set());
  const dismissedKeys = useRef<Set<string>>(new Set());
  const statusRef = useRef(status);
  statusRef.current = status;

  const refresh = useCallback(async (silent = false) => {
    if (!silent) setRefreshing(true);
    try {
      const next = await fetchKnowledgeStatus();
      if (!alive.current) return;
      setStatus(next);
      setUnavailableMsg("");
      setLoadError("");
      // Merge server jobs with local upload entries without losing upload-in-progress items.
      setLocalJobs((prev) => {
        const uploadingLocals = prev.filter((j) => j.status === "uploading");
        const prevByJobId = new Map(
          prev.filter((j) => j.jobId).map((j) => [j.jobId, j]),
        );
        const byId = new Map<string, LocalJob>();
        for (const j of next.jobs) {
          const localPrev = prevByJobId.get(j.jobId);
          const entry: LocalJob = localPrev
            ? { ...j, clientKey: localPrev.clientKey }
            : toLocalJob(j);
          if (isActiveJob(entry.status) && localPrev)
            entry.progress = Math.max(entry.progress, localPrev.progress * 0.8);
          byId.set(j.jobId, entry);
        }
        const serverIds = new Set(next.jobs.map((j) => j.jobId));
        // Keep locally rejected files (clientKey upload- with empty jobId) until user dismisses them.
        const keptLocalFailed = prev.filter(
          (j) => !j.jobId && j.status === "failed",
        );
        const merged = [
          ...uploadingLocals,
          ...byId.values(),
          ...keptLocalFailed,
        ].filter(
          (j) =>
            !dismissedKeys.current.has(j.clientKey) &&
            !dismissedKeys.current.has(j.jobId),
        );
        // Active items pinned to top, stable order otherwise.
        return merged
          .sort(
            (a, b) =>
              Number(isActiveJob(b.status)) - Number(isActiveJob(a.status)),
          )
          .slice(0, 12);
      });
    } catch (err) {
      if (!alive.current) return;
      if (err instanceof KnowledgeUnavailableError) {
        setUnavailableMsg(err.message);
      } else {
        setLoadError(err instanceof Error ? err.message : "获取知识库状态失败");
      }
    } finally {
      if (alive.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, []);

  useEffect(() => {
    alive.current = true;
    refresh();
    return () => {
      alive.current = false;
      uploadAborters.current.forEach((c) => c.abort());
      uploadAborters.current.clear();
    };
  }, [refresh]);

  // Poll active jobs and refresh status once a job transitions to done.
  useEffect(() => {
    const timer = window.setInterval(async () => {
      const activeIds = localJobs
        .filter((j) => j.jobId && isActiveJob(j.status))
        .map((j) => j.jobId);
      for (const id of activeIds.slice(0, 4)) {
        try {
          const updated = await fetchKnowledgeJob(id);
          if (!alive.current) return;
          setLocalJobs((prev) =>
            prev.map((j) =>
              j.jobId === id
                ? {
                    ...updated,
                    progress: isActiveJob(updated.status)
                      ? Math.max(j.progress, updated.progress)
                      : updated.progress,
                    clientKey: j.clientKey,
                  }
                : j,
            ),
          );
          if (updated.status === "done" && !knownDone.current.has(id)) {
            knownDone.current.add(id);
            refresh(true);
          }
        } catch {
          /* Keep polling quietly on transient errors. */
        }
      }
    }, 1400);
    return () => window.clearInterval(timer);
  }, [localJobs, refresh]);

  function startUpload(file: File) {
    const error = validateKnowledgeFile(file);
    const tempKey = `upload-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    if (error) {
      const rejected: LocalJob = {
        clientKey: tempKey,
        jobId: "",
        fileName: file.name,
        status: "failed",
        chunks: 0,
        message: error,
        progress: 100,
        size: file.size,
      };
      setLocalJobs((prev) => [rejected, ...prev].slice(0, 12));
      return;
    }

    const controller = new AbortController();
    uploadAborters.current.set(tempKey, controller);
    const placeholder: LocalJob = {
      clientKey: tempKey,
      jobId: "",
      fileName: file.name,
      status: "uploading",
      chunks: 0,
      message: "正在上传文件",
      progress: 0,
      size: file.size,
    };
    setLocalJobs((prev) => [placeholder, ...prev].slice(0, 12));

    uploadKnowledgeFile(file, {
      signal: controller.signal,
      onProgress: (percent) => {
        if (!alive.current) return;
        setLocalJobs((prev) =>
          prev.map((j) =>
            j.clientKey === tempKey
              ? {
                  ...j,
                  progress: Math.max(j.progress, percent),
                  message:
                    percent >= 100 ? "上传完成，提交入库任务" : "正在上传文件",
                }
              : j,
          ),
        );
      },
    })
      .then((job) => {
        uploadAborters.current.delete(tempKey);
        if (!alive.current) return;
        setLocalJobs((prev) =>
          prev.map((j) =>
            j.clientKey === tempKey ? { ...job, clientKey: j.clientKey } : j,
          ),
        );
        if (job.status === "done") {
          knownDone.current.add(job.jobId);
          refresh(true);
        }
      })
      .catch((err) => {
        uploadAborters.current.delete(tempKey);
        if (!alive.current || (err as Error)?.name === "AbortError") return;
        const message =
          err instanceof KnowledgeUnavailableError
            ? "当前后端未开放 HTTP 上传接口，文件未上传"
            : err instanceof Error
              ? err.message
              : "上传失败";
        if (err instanceof KnowledgeUnavailableError)
          setUnavailableMsg("当前后端未开放 HTTP 上传接口，文件未上传");
        setLocalJobs((prev) =>
          prev.map((j) =>
            j.clientKey === tempKey ? { ...j, status: "failed", message } : j,
          ),
        );
      });
  }

  function cancelUpload(job: LocalJob) {
    const controller = uploadAborters.current.get(job.clientKey);
    controller?.abort();
    uploadAborters.current.delete(job.clientKey);
    setLocalJobs((prev) => prev.filter((j) => j.clientKey !== job.clientKey));
  }

  function onDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    e.stopPropagation();
    setDragOver(false);
    const files = Array.from(e.dataTransfer.files ?? []);
    files.slice(0, 5).forEach(startUpload);
  }

  const documents = status?.documents ?? [];
  const sourceFiles = status?.sourceFiles ?? [];
  const serviceState = unavailableMsg
    ? "offline"
    : !status || isBusy(localJobs)
      ? "busy"
      : status.service === "ready"
        ? "ready"
        : "offline";
  const serviceText = unavailableMsg
    ? "管理接口未连接"
    : !status
      ? "正在读取状态…"
      : "知识库服务正常";

  const stats = useMemo(
    () => [
      {
        Icon: BookOpen,
        label: "已入库文档",
        value: documents.length || status?.totalDocuments || 0,
        unit: "份",
      },
      {
        Icon: Layers,
        label: "向量片段",
        value: status?.totalChunks ?? 0,
        unit: "个",
      },
      {
        Icon: Database,
        label: "资料源文件",
        value: sourceFiles.length,
        unit: "份",
      },
    ],
    [
      documents.length,
      status?.totalDocuments,
      status?.totalChunks,
      sourceFiles.length,
    ],
  );

  return (
    <div className="kb-panel" aria-busy={loading && !status}>
      <div className="kb-statusbar">
        <span className="kb-status-left">
          <i className="kb-dot" data-state={serviceState} aria-hidden="true" />
          <span>{serviceText}</span>
        </span>
        <button
          type="button"
          className="kb-icon-btn"
          aria-label="刷新知识库状态"
          title="刷新状态"
          onClick={() => refresh()}
          disabled={refreshing}
        >
          <RefreshCw size={14} className={refreshing ? "kb-spin" : ""} />
        </button>
      </div>

      {unavailableMsg && (
        <div className="kb-notice" role="status">
          <strong>当前为预览或未接入状态</strong>
          <p>
            {unavailableMsg}。项目原生入库方式是把 PDF / Docx 放入{" "}
            <code>data/documents/</code>{" "}
            后让助手入库；本面板未改动任何后端代码。
          </p>
        </div>
      )}
      {loadError && !unavailableMsg && (
        <div className="kb-notice" data-tone="error" role="alert">
          {loadError}
        </div>
      )}

      <div className="kb-metrics">
        {stats.map(({ Icon, label, value, unit }) => (
          <div key={label} className="kb-metric">
            <span className="kb-metric-icon">
              <Icon size={15} aria-hidden="true" />
            </span>
            <div className="kb-metric-text">
              <strong>
                {value}
                <small>{unit}</small>
              </strong>
              <span>{label}</span>
            </div>
          </div>
        ))}
      </div>

      <div
        className={"kb-dropzone" + (dragOver ? " is-dragover" : "")}
        role="button"
        tabIndex={0}
        aria-label="上传 PDF Docx HTML 文件"
        onClick={() => fileInput.current?.click()}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            fileInput.current?.click();
          }
        }}
        onDragOver={(e) => {
          e.preventDefault();
          e.dataTransfer.dropEffect = "copy";
          setDragOver(true);
        }}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node))
            setDragOver(false);
        }}
        onDrop={onDrop}
      >
        <span className="kb-drop-icon">
          <Upload size={18} aria-hidden="true" />
        </span>
        <div className="kb-drop-text">
          <strong>
            {dragOver ? "松开鼠标即可上传" : "点击选择或拖入文件"}
          </strong>
          <span>支持 PDF / Docx / HTML，单个文件不超过 50 MB</span>
        </div>
        <input
          ref={fileInput}
          type="file"
          hidden
          multiple
          accept=".pdf,.docx,.html,.htm,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,text/html"
          onChange={(e) => {
            const files = Array.from(e.target.files ?? []);
            files.slice(0, 5).forEach(startUpload);
            e.target.value = "";
          }}
        />
      </div>

      {localJobs.length > 0 && (
        <section className="kb-section" aria-label="处理任务">
          <div className="kb-section-head">
            <h4>处理任务</h4>
            <button
              type="button"
              className="kb-text-btn"
              onClick={() =>
                setLocalJobs((prev) => {
                  prev
                    .filter((j) => !isActiveJob(j.status))
                    .forEach((j) => {
                      dismissedKeys.current.add(j.clientKey);
                      if (j.jobId) dismissedKeys.current.add(j.jobId);
                    });
                  return prev.filter((j) => isActiveJob(j.status));
                })
              }
            >
              清除已结束
            </button>
          </div>
          <ul className="kb-job-list">
            {localJobs.map((job) => {
              const active = isActiveJob(job.status);
              const done = job.status === "done";
              return (
                <li
                  key={job.clientKey}
                  className="kb-job-item"
                  data-status={job.status}
                >
                  <span className="kb-job-file-icon">
                    <FileText size={16} aria-hidden="true" />
                  </span>
                  <div className="kb-job-body">
                    <div className="kb-job-top">
                      <span className="kb-job-name" title={job.fileName}>
                        {job.fileName}
                      </span>
                      <span className="kb-job-status" data-status={job.status}>
                        {done ? (
                          <span className="kb-check-slot">
                            <Check
                              size={12}
                              className="kb-check"
                              aria-hidden="true"
                            />
                          </span>
                        ) : active ? (
                          <i
                            className="kb-dot"
                            data-state="busy"
                            aria-hidden="true"
                          />
                        ) : null}
                        <span>{statusLabel(job.status as JobStatus)}</span>
                      </span>
                    </div>
                    {active ? (
                      <>
                        <div
                          className="kb-progress"
                          role="progressbar"
                          aria-label={`${job.fileName} 处理进度`}
                          aria-valuemin={0}
                          aria-valuemax={100}
                          aria-valuenow={Math.round(job.progress)}
                        >
                          <i
                            style={{
                              transform: `scaleX(${Math.min(100, Math.max(0, job.progress)) / 100})`,
                            }}
                          />
                        </div>
                        <div className="kb-job-meta">
                          <span>{job.message}</span>
                          <span>{Math.round(job.progress)}%</span>
                        </div>
                      </>
                    ) : (
                      <p
                        className="kb-job-msg"
                        data-error={job.status === "failed"}
                      >
                        {job.message}
                        {done && job.chunks && !job.message.includes("片段")
                          ? `（${job.chunks} 片段）`
                          : ""}
                      </p>
                    )}
                  </div>
                  {job.status === "uploading" && (
                    <button
                      type="button"
                      className="kb-icon-btn"
                      aria-label="取消上传"
                      title="取消上传"
                      onClick={() => cancelUpload(job)}
                    >
                      <X size={14} />
                    </button>
                  )}
                  {!active && (
                    <button
                      type="button"
                      className="kb-icon-btn"
                      aria-label="移除这条记录"
                      title="移除记录"
                      onClick={() => {
                        dismissedKeys.current.add(job.clientKey);
                        if (job.jobId) dismissedKeys.current.add(job.jobId);
                        setLocalJobs((prev) =>
                          prev.filter((j) => j.clientKey !== job.clientKey),
                        );
                      }}
                    >
                      <X size={13} />
                    </button>
                  )}
                </li>
              );
            })}
          </ul>
        </section>
      )}

      <section className="kb-section" aria-label="文档列表">
        <div className="kb-section-head">
          <h4>已入库文档{documents.length ? `（${documents.length}）` : ""}</h4>
        </div>
        {documents.length > 0 ? (
          <ul className="kb-doc-list">
            {documents.map((doc) => (
              <li key={doc.fileName}>
                <span
                  className="kb-ext-badge"
                  data-kind={extBadge(doc.fileName)}
                >
                  {extBadge(doc.fileName)}
                </span>
                <div className="kb-doc-info">
                  <span className="kb-doc-name" title={doc.fileName}>
                    {doc.fileName}
                  </span>
                  {doc.ingestedAt && (
                    <small>{formatDate(doc.ingestedAt)} 入库</small>
                  )}
                </div>
                <span className="kb-doc-chunks">{doc.chunks} 片段</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="kb-empty">
            {loading
              ? "正在加载文档列表…"
              : unavailableMsg
                ? "连接知识库服务后可在此查看已入库文档。"
                : "知识库还是空的，先上传一份 PDF、Docx 或 HTML 文件吧。"}
          </p>
        )}
      </section>
    </div>
  );
}

function isBusy(jobs: LocalJob[]): boolean {
  return jobs.some((j) => isActiveJob(j.status));
}
