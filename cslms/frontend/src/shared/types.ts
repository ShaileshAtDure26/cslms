export type Severity = "low" | "medium" | "high" | "critical";
export type Priority = "p1" | "p2" | "p3" | "p4";
export type Status =
  | "new" | "triaged" | "in_analysis" | "pending_ccb" | "assigned" | "in_progress" | "blocked"
  | "waiting_for_reporter" | "resolved" | "in_verification" | "verified" | "released" | "closed"
  | "rejected" | "reopened" | "duplicate";
export type TicketType = "request" | "defect" | "enhancement" | "incident" | "epic" | "story" | "task" | "subtask";

export interface Me {
  id: string;
  email: string;
  display_name: string;
  kind: "customer" | "staff" | "service";
  organization_id: string;
  organization_name: string;
  mfa_enabled: boolean;
  mfa_required: boolean;
  roles: { role: string; scope_type: string; scope_id: string | null }[];
  permissions: string[];
}

export interface CustomerTicket {
  id: string;
  key: string;
  type: TicketType;
  title: string;
  description: string;
  stage: string;
  priority: Priority | null;
  component_id: string | null;
  environment_details: string;
  business_impact: string;
  resolution_summary: string;
  duplicate_of_key: string | null;
  can_reopen: boolean;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface StaffTicket {
  status_labels?: Record<string, string>;   // project's staff-facing status names (Phase 7.2)
  id: string;
  key: string;
  organization_id: string;
  project_id: string;
  parent_id: string | null;
  reporter_id: string;
  assignee_id: string | null;
  component_id: string | null;
  type: TicketType;
  status: Status;
  customer_stage: string;
  severity: Severity | null;
  priority: Priority | null;
  title: string;
  description: string;
  environment_details: string;
  business_impact: string;
  arch_risk_score: number;
  is_breaking_change: boolean;
  story_points: string | null;
  sprint_id?: string | null;
  labels: string[];
  backlog_rank?: number | null;
  resolution_code: string | null;
  fix_version: string | null;
  customer_resolution_summary: string;
  status_reason: string | null;
  blocked_reason_code: string | null;
  canonical_ticket_id: string | null;
  sla_due_at: string | null;
  resolved_at: string | null;
  closed_at: string | null;
  version: number;
  created_at: string;
  updated_at: string;
  allowed_transitions: Status[];
}

export interface QueueItem extends StaffTicket {
  organization_name: string;
  tenant_tier: string;
  suggested_priority: Priority | null;
}

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
  facets?: Record<string, Record<string, number>> | null;
}

export interface CustomerComment {
  id: string;
  content: string;
  author_name: string;
  created_at: string;
}

export interface StaffComment extends CustomerComment {
  author_id: string;
  audience: "public" | "internal";
}

export interface Attachment {
  id: string;
  file_name: string;
  content_type: string;
  size_bytes: number;
  created_at: string;
  available: boolean;
  audience?: "public" | "internal";
}

export interface Project {
  id: string;
  key: string;
  name: string;
  description: string;
}

export interface SlaClockStaff {
  kind: "first_response" | "resolution";
  status: string;
  target_seconds: number;
  elapsed_seconds: number;
  percent: number;
  due_at: string | null;
  paused: boolean;
  stopped_at: string | null;
  breached_at: string | null;
}

export interface SlaClockCustomer {
  kind: "first_response" | "resolution";
  due_at: string | null;
  paused: boolean;
  met: boolean;
  breached: boolean;
}

export interface Notification {
  id: string;
  subject: string;
  body: string;
  created_at: string;
  read_at: string | null;
}

export interface Similar {
  id: string;
  key: string;
  title: string;
  score: number;
  stage?: string;
  status?: Status;
}

export interface UserRow {
  id: string;
  organization_id: string;
  email: string;
  display_name: string;
  kind: string;
  status: string;
}
