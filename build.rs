fn main() {
    let config = slint_build::CompilerConfiguration::new().with_style("fluent-dark".into());
    slint_build::compile_with_config("ui/app.slint", config).expect("ui/app.slint");
    // Explorer, Start, the taskbar and the tray all read this
    winresource::WindowsResource::new().set_icon("assets/spill.ico").compile().expect("icon");
}
