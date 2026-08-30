use std::io;
use std::net::TcpListener;

/// Ask Windows for an available loopback port.
///
/// Port 0 delegates selection to the OS. We release the temporary listener before the child
/// binds the port, so a tiny race remains; the supervisor treats bind/startup failure as a
/// startup failure and can be retried from the UI. For a local single-user desktop app this is
/// preferable to hard-coded ports that routinely collide with developer services.
pub fn allocate_loopback_port() -> io::Result<u16> {
    let listener = TcpListener::bind(("127.0.0.1", 0))?;
    Ok(listener.local_addr()?.port())
}

#[cfg(test)]
mod tests {
    use super::allocate_loopback_port;

    #[test]
    fn allocated_port_is_non_zero() {
        assert!(allocate_loopback_port().expect("port") > 0);
    }
}
