mod commands;
mod runtime;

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
        ])
        .build(tauri::generate_context!())
        .expect("error while building Nexus-Brain");

    app.run(|app_handle, event| {
        if matches!(event, RunEvent::Exit) {
            // The normal application exit path waits for children to terminate, preventing the
            // common desktop-sidecar problem where Python/Qdrant processes survive the window.
            let supervisor = app_handle.state::<RuntimeSupervisor>();
            tauri::async_runtime::block_on(supervisor.stop_all());
        }
    });
}
