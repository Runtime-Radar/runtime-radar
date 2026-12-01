{{- define "reverse-proxy.hosts" -}}
  {{- $hosts := append .Values.ingress.tls.hosts .Values.ingress.hostname }}
  {{- $hostname := include "common.cs.ownCsUrl" . | urlParse | pluck "hostname" | first }}
  {{- append $hosts $hostname | compact | uniq | dict "hosts" | toYaml }}
{{- end -}}

{{- define "reverse-proxy.tls.secretName" -}}
{{- default (printf "%s-ingress-crt" (include "common.cs.basename" .)) ((.Values.ingress).tls).existingSecret -}}
{{- end -}}

{{- define "reverse-proxy.gatewayApi.host" -}}
{{- $host := include "common.cs.ownCsUrl" . | urlParse | pluck "hostname" | first -}}
{{- if .Values.gatewayApi.hostname -}}
{{- .Values.gatewayApi.hostname -}}
{{- else if and $host (not (contains ":" $host)) (not (regexMatch "^\\d{1,3}\\.\\d{1,3}\\.\\d{1,3}\\.\\d{1,3}$" $host)) -}}
{{- $host -}}
{{- end -}}
{{- end -}}

{{- define "reverse-proxy.gatewayApi.hosts" -}}
  {{- $hosts := append .Values.gatewayApi.tls.hosts (include "reverse-proxy.gatewayApi.host" .) }}
  {{- $hostname := include "common.cs.ownCsUrl" . | urlParse | pluck "hostname" | first }}
  {{- append $hosts $hostname | compact | uniq | dict "hosts" | toYaml }}
{{- end -}}

{{- define "reverse-proxy.gatewayApi.tls.secretName" -}}
{{- default (printf "%s-gateway-crt" (include "common.cs.basename" .)) .Values.gatewayApi.tls.existingSecret -}}
{{- end -}}

{{/*
TLS mode of the Gateway HTTPS listener:
  Passthrough - TLS is terminated by reverse-proxy (default, requires global TLS)
  Terminate   - TLS is terminated by the Gateway with the provided certificate (default when a certificate is provided)
  ""          - no HTTPS listener (global TLS is disabled and no certificate is provided)
*/}}
{{- define "reverse-proxy.gatewayApi.tls.mode" -}}
{{- $hasCert := not (empty (or .Values.gatewayApi.tls.existingSecret .Values.gatewayApi.tls.cert)) -}}
{{- $mode := .Values.gatewayApi.tls.mode | default ($hasCert | ternary "Terminate" "Passthrough") -}}
{{- if not (has $mode (list "Passthrough" "Terminate")) -}}
{{- fail (printf "reverse-proxy.gatewayApi.tls.mode must be Passthrough or Terminate, got '%s'" $mode) -}}
{{- end -}}
{{- if and (eq $mode "Passthrough") (ne (include "common.cs.tls.enabled" .) "true") -}}
{{- if .Values.gatewayApi.tls.mode -}}
{{- fail "reverse-proxy.gatewayApi.tls.mode=Passthrough requires TLS on reverse-proxy (global.tls.enabled)" -}}
{{- end -}}
{{- else -}}
{{- $mode -}}
{{- end -}}
{{- end -}}

{{/* Port of the HTTP to HTTPS redirect: gateway.httpRedirectPort, port of the https global.ownCsUrl, gateway.ports.https */}}
{{- define "reverse-proxy.gatewayApi.redirectPort" -}}
{{- $url := include "common.cs.ownCsUrl" . | urlParse -}}
{{- $port := "" -}}
{{- if and (eq (get $url "scheme") "https") (regexMatch ":[0-9]+$" (get $url "host")) -}}
{{- $port = splitList ":" (get $url "host") | last -}}
{{- end -}}
{{- .Values.gatewayApi.httpRedirectPort | default $port | default .Values.gatewayApi.ports.https -}}
{{- end -}}
