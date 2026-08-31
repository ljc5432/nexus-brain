use std::env;
use std::path::{Path, PathBuf};

use tauri::{AppHandle, Manager};

const QDRANT_VERSION: &str = "1.19.0";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(super) enum RuntimeMode {
    Development,
    Packaged,
}

#[derive(Debug, Clone)]
pub(super) struct ProcessLaunch {
    pub executable: PathBuf,
    pub args: Vec<String>,
    pub cwd: PathBuf,
}

#[derive(Debug, Clone)]
pub(super) struct RuntimeLayout {
    mode: RuntimeMode,
    root: PathBuf,
}

impl RuntimeLayout {
    pub fn resolve(app: &AppHandle) -> Result<Self, String> {
        if let Ok(runtime_root) = env::var("NEXUS_PACKAGED_RUNTIME_ROOT") {
            let root = PathBuf::from(runtime_root);
            return Self::packaged(root);
        }

        if cfg!(debug_assertions) {
            return Self::development(project_root()?);
        }

        let resources = app
            .path()
            .resource_dir()
            .map_err(|error| format!("cannot resolve packaged resource directory: {error}"))?;
        Self::packaged(resources.join("runtime"))
    }

    fn development(root: PathBuf) -> Result<Self, String> {
        let python = root.join(".venv/Scripts/python.exe");
        if !python.is_file() {
            return Err(format!(
                "Python runtime missing: {}. Run scripts\\bootstrap.cmd first.",
                python.display()
            ));
        }
        let qdrant = root
            .join("vendor/qdrant")
            .join(QDRANT_VERSION)
            .join("qdrant.exe");
        if !qdrant.is_file() {
            return Err(format!(
                "Qdrant {QDRANT_VERSION} is missing: {}. Run scripts\\bootstrap-runtime.ps1.",
                qdrant.display()
            ));
        }
        Ok(Self {
            mode: RuntimeMode::Development,
            root,
        })
    }

    fn packaged(root: PathBuf) -> Result<Self, String> {
        let runtime = root.join("python/nexus-runtime.exe");
        if !runtime.is_file() {
            return Err(format!(
                "Packaged Python runtime missing: {}",
                runtime.display()
            ));
        }
        let qdrant = root.join("qdrant/qdrant.exe");
        if !qdrant.is_file() {
            return Err(format!(
                "Packaged Qdrant runtime missing: {}",
                qdrant.display()
            ));
        }
        Ok(Self {
            mode: RuntimeMode::Packaged,
            root,
        })
    }

    pub fn api(&self) -> ProcessLaunch {
        match self.mode {
            RuntimeMode::Development => ProcessLaunch {
                executable: self.root.join(".venv/Scripts/python.exe"),
                args: vec!["-m".into(), "nexus_api.server".into()],
                cwd: self.root.clone(),
            },
            RuntimeMode::Packaged => ProcessLaunch {
                executable: self.root.join("python/nexus-runtime.exe"),
                args: vec!["api".into()],
                cwd: self.root.join("python"),
            },
        }
    }

    pub fn worker(&self) -> ProcessLaunch {
        match self.mode {
            RuntimeMode::Development => ProcessLaunch {
                executable: self.root.join(".venv/Scripts/python.exe"),
                args: vec!["-m".into(), "nexus_worker.server".into()],
                cwd: self.root.clone(),
            },
            RuntimeMode::Packaged => ProcessLaunch {
                executable: self.root.join("python/nexus-runtime.exe"),
                args: vec!["worker".into()],
                cwd: self.root.join("python"),
            },
        }
    }

    pub fn qdrant(&self) -> ProcessLaunch {
        let executable = match self.mode {
            RuntimeMode::Development => self
                .root
                .join("vendor/qdrant")
                .join(QDRANT_VERSION)
                .join("qdrant.exe"),
            RuntimeMode::Packaged => self.root.join("qdrant/qdrant.exe"),
        };
        let cwd = executable.parent().unwrap_or(Path::new(".")).to_path_buf();
        ProcessLaunch {
            executable,
            args: Vec::new(),
            cwd,
        }
    }

    pub fn data_dir(&self, app: &AppHandle) -> Result<PathBuf, String> {
        let base = app
            .path()
            .app_data_dir()
            .map_err(|error| format!("cannot resolve app data directory: {error}"))?;
        Ok(isolated_data_dir(base, self.mode))
    }

    pub fn process_environment(&self) -> Vec<(String, String)> {
        let mut values = vec![(
            "NEXUS_PROFILE".into(),
            match self.mode {
                RuntimeMode::Development => "dev".into(),
                RuntimeMode::Packaged => "prod".into(),
            },
        )];

        if self.mode == RuntimeMode::Development {
            values.push((
                "PYTHONPATH".into(),
                format!(
                    "{};{};{};{}",
                    self.root.join("apps/api/src").display(),
                    self.root.join("apps/worker/src").display(),
                    self.root.join("packages/core/src").display(),
                    self.root.join("packages/agent_runtime/src").display()
                ),
            ));
        }

        if let Some(commit) = option_env!("NEXUS_BUILD_COMMIT") {
            values.push(("NEXUS_BUILD_COMMIT".into(), commit.into()));
        }
        if let Some(build_time) = option_env!("NEXUS_BUILD_TIME_UTC") {
            values.push(("NEXUS_BUILD_TIME_UTC".into(), build_time.into()));
        }
        values
    }
}

fn isolated_data_dir(base: PathBuf, mode: RuntimeMode) -> PathBuf {
    if mode == RuntimeMode::Packaged {
        return base;
    }

    let Some(name) = base.file_name().and_then(|value| value.to_str()) else {
        return base.join("dev");
    };
    base.with_file_name(format!("{name}-dev"))
}

fn project_root() -> Result<PathBuf, String> {
    if let Ok(override_root) = env::var("NEXUS_PROJECT_ROOT") {
        return Ok(PathBuf::from(override_root));
    }

    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../..")
        .canonicalize()
        .map_err(|error| format!("cannot resolve repository root: {error}"))
}

#[cfg(test)]
mod tests {
    use std::fs;

    use super::{RuntimeLayout, RuntimeMode};

    #[test]
    fn packaged_layout_uses_single_python_runtime_for_api_and_worker() {
        let root =
            std::env::temp_dir().join(format!("nexus-runtime-layout-{}", std::process::id()));
        let python_dir = root.join("python");
        let qdrant_dir = root.join("qdrant");
        fs::create_dir_all(&python_dir).expect("create python dir");
        fs::create_dir_all(&qdrant_dir).expect("create qdrant dir");
        fs::write(python_dir.join("nexus-runtime.exe"), b"").expect("write runtime stub");
        fs::write(qdrant_dir.join("qdrant.exe"), b"").expect("write qdrant stub");

        let layout = RuntimeLayout::packaged(root.clone()).expect("packaged layout");
        assert_eq!(layout.mode, RuntimeMode::Packaged);
        assert_eq!(layout.api().executable, layout.worker().executable);
        assert_eq!(layout.api().args, vec!["api".to_string()]);
        assert_eq!(layout.worker().args, vec!["worker".to_string()]);
        assert_eq!(layout.qdrant().executable, root.join("qdrant/qdrant.exe"));

        let environment = layout.process_environment();
        assert!(environment
            .iter()
            .any(|(key, value)| key == "NEXUS_PROFILE" && value == "prod"));
        assert!(!environment.iter().any(|(key, _)| key == "PYTHONPATH"));

        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn development_and_packaged_data_directories_are_isolated() {
        let base = std::env::temp_dir().join("com.nexusbrain.desktop");
        assert_eq!(
            super::isolated_data_dir(base.clone(), RuntimeMode::Development),
            base.with_file_name("com.nexusbrain.desktop-dev")
        );
        assert_eq!(
            super::isolated_data_dir(base.clone(), RuntimeMode::Packaged),
            base
        );
    }
}
