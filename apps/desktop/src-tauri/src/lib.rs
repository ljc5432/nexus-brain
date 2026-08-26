mod commands;
mod runtime;

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;

use runtime::RuntimeSupervisor;
use tauri::{Manager, RunEvent};

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let mut builder = tauri::Builder::default();

    // Register single-instance first. A second launch focuses the existing window instead of
    // starting a second API/Qdrant/worker process set.
    #[cfg(desktop)]
    {
        builder = builder.plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.show();
                let _ = window.set_focus();
            }
        }));
    }

    let app = builder
        .setup(|app| {
            let supervisor = RuntimeSupervisor::new(app.handle())
                .map_err(std::io::Error::other)?;
            app.manage(supervisor);

            let handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                let supervisor = handle.state::<RuntimeSupervisor>();
                if let Err(error) = supervisor.start_all().await {
                    eprintln!("Nexus runtime failed to start: {error}");
                }
            });
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            commands::runtime_snapshot,
            commands::runtime_restart,
            commands::runtime_logs,
            commands::complete_first_run,
            commands::local_api_request,
            commands::local_api_stream,
            commands::local_api_upload,
        ])
        .build(tauri::generate_context!())
        .expect("error while building Nexus-Brain");

    // ExitRequested fires while the async runtime is still alive. Prevent the first exit request,
    // stop every managed child, then request exit again. Waiting until RunEvent::Exit is too late:
    // the event loop is already tearing down and sidecars can survive with Qdrant WAL locks open.
    let shutdown_started = Arc::new(AtomicBool::new(false));
    app.run(move |app_handle, event| match event {
        RunEvent::ExitRequested { code, api, .. } => {
            if !shutdown_started.swap(true, Ordering::SeqCst) {
                api.prevent_exit();
                let handle = app_handle.clone();
                let exit_code = code.unwrap_or(0);
                tauri::async_runtime::spawn(async move {
                    let supervisor = handle.state::<RuntimeSupervisor>();
                    supervisor.stop_all().await;
                    handle.exit(exit_code);
                });
            }
        }
        RunEvent::Exit => {
            // Fallback for exit paths that bypassed ExitRequested. This is intentionally
            // synchronous because there is no later lifecycle event available for cleanup.
            if !shutdown_started.swap(true, Ordering::SeqCst) {
                let supervisor = app_handle.state::<RuntimeSupervisor>();
                tauri::async_runtime::block_on(supervisor.stop_all());
            }
        }
        _ => {}
    });
}
