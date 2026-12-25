# CoachDevOps AI Lab 03 — update

Complete starter project for the [CoachDevOps Kubernetes AI Agent tutorial](https://www.coachdevops.com/2026/12/kubernetes-ai-agent-troubleshooting.html). No real credentials are included. Clone or extract the project, create a virtual environment, copy .env.example to .env, fill in your API key and Kubernetes context, and install requirements. Keep .env private.

Create the disposable namespace and deploy both workloads before running Streamlit. If you already have ai-lab03, verify it is your intended lab namespace before reusing it.

For the local Docker Desktop lab:
```bash
kubectl --context docker-desktop create namespace ai-lab03
kubectl --context docker-desktop apply -f deployment.yaml
kubectl --context docker-desktop apply -f deployment-healthy.yaml
kubectl --context docker-desktop -n ai-lab03 rollout status deployment/ai-lab03-healthy --timeout=120s
kubectl --context docker-desktop -n ai-lab03 get pods
python -m pip install -r requirements.txt
python -m streamlit run app.py
```
Expected: one failing pod from the original Deployment, one ready pod from the healthy Deployment. The selectors are distinct. Refresh the UI after changes.

Investigate both pods (including repeating the investigation). Verify all three evidence indicators are green. The failing pod should identify the configuration error from logs, and the healthy pod should report no fix needed. Review retrieved evidence. Do not apply remediation until it has been verified.

Manual repair of original failing deployment:
```bash
kubectl --context docker-desktop -n ai-lab03 set env deployment/ai-lab03 APP_MODE=ready
kubectl --context docker-desktop -n ai-lab03 rollout status deployment/ai-lab03 --timeout=120s
```
Refresh, select new pod and investigate. Both pods should now be ready.

Cleanup (disposable lab only): 
```bash
kubectl --context docker-desktop -n ai-lab03 delete deployment ai-lab03 ai-lab03-healthy
```

The tool interface is read-only and scoped to the two lab app labels. The underlying kubeconfig may grant more privileges; use a restricted identity for real environments. Logs and events are sent to OpenAI, use synthetic lab evidence only. This update has been syntax-checked and tested with mocked kubectl results, not executed against your Mac or live OpenAI credentials.
