# Installation on Windows

Use a short local folder with write access. Extract the whole ZIP before running commands. Open PowerShell in the folder containing `README.md`. The first installation needs internet access for the pinned packages. Once built, the application runs locally.

## 1. Check the prerequisites

Use **64-bit Python 3.14.6**. The forecast packages verify the exact Python and scientific library versions. Use Node.js 22.12 or a later compatible release with npm. The release build was checked with Node.js 25.3.0 and npm 11.6.2.

```powershell
python --version
node --version
npm --version
```

If multiple Python installations exist, use the full path to the 3.14.6 executable for the first command below. The virtual environment is local to this copy.

## 2. Install and build once

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe -m pip check
npm ci --prefix frontend
npm run build --prefix frontend
```

Stop if a command fails. Keep the two lockfiles and the files under `outputs/model_training` unchanged. Only use the supplied trusted model artifacts.

## 3. Start and stop

Use a new PowerShell session without custom `HWA_*` environment overrides. Keep ports 5000, 5001 and 5002 free. Run the following command from the same folder on every launch.

```powershell
.\.venv\Scripts\python.exe -m scripts.start_system
```

Wait for all five components to start. Open <http://127.0.0.1:5000> in a WebGL-capable browser. On first use, create an administrator and choose your own password of at least 12 characters. Sign in and check **ML process** for the running worker, Spline V6 and 44.5%. See [Staff user guide](User_Guide.md) to create other accounts.

Press **Ctrl+C** in the launcher terminal to stop. Accounts, visits and saved activity persist in `data/runtime/workflow.sqlite3`. Keep this directory private. Use a separate extraction for a fresh demonstration.

## Troubleshooting

| Symptom | Action |
| --- | --- |
| Port occupied or database already owned | Close the previous launcher with Ctrl+C. Check which application owns the port before retrying. |
| Missing frontend | Run the two npm commands above. The launcher serves the production build. |
| Environment or checksum mismatch | Verify Python 3.14.6, reinstall the locked packages in a clean environment and restore the original source and model bytes. Keep the integrity checks enabled. |
| Missing results | Check worker status, the selected visit and the service logs under `data/runtime/service-logs/`. |
| 3D view unavailable | Check WebGL and hardware acceleration in the browser. The department shortcuts remain available. |

For an explicit comparison with the earlier model, stop the launcher and run `.\.venv\Scripts\python.exe -m scripts.start_system --forecast-profile legacy`. This selects the 50% legacy threshold for manual visits. Restart normally to restore the 44.5% default. Previously saved records retain their model version and threshold.
