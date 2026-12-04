{{- define "cslms.name" -}}{{ .Release.Name }}{{- end -}}

{{- define "cslms.labels" -}}
app.kubernetes.io/name: cslms
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end -}}

{{- define "cslms.podSecurity" -}}
securityContext:
  runAsNonRoot: true
  runAsUser: 10001
  fsGroup: 10001
  seccompProfile:
    type: RuntimeDefault
{{- end -}}

{{- define "cslms.containerSecurity" -}}
securityContext:
  allowPrivilegeEscalation: false
  readOnlyRootFilesystem: true
  capabilities:
    drop: ["ALL"]
{{- end -}}

{{- define "cslms.env" -}}
envFrom:
  - secretRef:
      name: {{ .Values.existingSecret }}
env:
  - name: CSLMS_ENVIRONMENT
    value: {{ .Values.environment | quote }}
  - name: CSLMS_PORTAL_BASE_URL
    value: {{ .Values.publicUrl | quote }}
  - name: CSLMS_STORAGE_PATH
    value: /app/var/storage
  - name: WEB_CONCURRENCY
    value: {{ .Values.api.workers | quote }}
{{- end -}}
