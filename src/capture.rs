//! Screen capture with DXGI Desktop Duplication. The GPU shrinks each screen to an eighth
//! (a mip level) before the CPU reads it, and an unchanged screen costs nothing.
use crate::logic::Frame;
use anyhow::{bail, Result};
use std::time::{Duration, Instant};
use windows::core::Interface;
use windows::Win32::Foundation::HMODULE;
use windows::Win32::Graphics::Direct3D::D3D_DRIVER_TYPE_UNKNOWN;
use windows::Win32::Graphics::Direct3D11::*;
use windows::Win32::Graphics::Dxgi::Common::*;
use windows::Win32::Graphics::Dxgi::*;

const MIP: u32 = 3;

struct Screen {
    left: i32,
    device: ID3D11Device,
    context: ID3D11DeviceContext,
    duplication: IDXGIOutputDuplication,
    textures: Option<(ID3D11Texture2D, ID3D11ShaderResourceView, ID3D11Texture2D)>,
    frame: Frame,
}

/// The screens, and the list they came from, which goes stale when a monitor comes or goes.
pub struct Screens(Vec<Screen>, IDXGIFactory1);

impl Screens {
    pub fn open() -> Result<Screens> {
        let mut screens = Vec::new();
        let factory: IDXGIFactory1 = unsafe { CreateDXGIFactory1()? };
        unsafe {
            for a in 0.. {
                let Ok(adapter) = factory.EnumAdapters1(a) else { break };
                let mut shared: Option<(ID3D11Device, ID3D11DeviceContext)> = None;
                for o in 0.. {
                    let Ok(output) = adapter.EnumOutputs(o) else { break };
                    let desc = output.GetDesc()?;
                    if shared.is_none() {
                        let (mut device, mut context) = (None, None);
                        D3D11CreateDevice(
                            &adapter,
                            D3D_DRIVER_TYPE_UNKNOWN,
                            HMODULE::default(),
                            D3D11_CREATE_DEVICE_SINGLETHREADED | D3D11_CREATE_DEVICE_PREVENT_INTERNAL_THREADING_OPTIMIZATIONS,
                            None,
                            D3D11_SDK_VERSION,
                            Some(&mut device),
                            None,
                            Some(&mut context),
                        )?;
                        shared = device.zip(context);
                    }
                    let Some((device, context)) = shared.clone() else { bail!("no graphics device") };
                    let duplication = output.cast::<IDXGIOutput1>()?.DuplicateOutput(&device)?;
                    screens.push(Screen {
                        left: desc.DesktopCoordinates.left,
                        device,
                        context,
                        duplication,
                        textures: None,
                        frame: Frame { w: 1, h: 1, rgb: vec![0; 3] },
                    });
                }
            }
        }
        if screens.is_empty() {
            bail!("no screens to capture");
        }
        screens.sort_by_key(|s| s.left);
        Ok(Screens(screens, factory))
    }

    /// Refresh whatever changed and return [leftmost, rightmost].
    pub fn grab(&mut self) -> Result<[Frame; 2]> {
        // Windows doesn't always drop the capture when a monitor returns, so ask
        if !unsafe { self.1.IsCurrent() }.as_bool() {
            bail!("the monitors changed");
        }
        for screen in &mut self.0 {
            screen.update()?;
        }
        Ok([self.0[0].frame.clone(), self.0[self.0.len() - 1].frame.clone()])
    }
}

impl Screen {
    fn update(&mut self) -> Result<()> {
        // a fresh capture has no picture for a moment, so wait for one; after that never wait
        let fresh = self.textures.is_none();
        let deadline = Instant::now() + Duration::from_millis(if fresh { 250 } else { 0 });
        loop {
            unsafe {
                let mut info = DXGI_OUTDUPL_FRAME_INFO::default();
                let mut resource = None;
                let wait = deadline.saturating_duration_since(Instant::now()).as_millis() as u32;
                match self.duplication.AcquireNextFrame(wait, &mut info, &mut resource) {
                    Err(e) if e.code() == DXGI_ERROR_WAIT_TIMEOUT => return Ok(()),
                    other => other?,
                }
                // LastPresentTime 0 means only the mouse moved and there is no picture: reading it gives black
                let picture = resource.filter(|_| info.LastPresentTime != 0);
                let result = picture.map(|r| self.shrink(&r.cast()?));
                self.duplication.ReleaseFrame()?;
                if let Some(result) = result {
                    return result;
                }
            }
            if Instant::now() >= deadline {
                return Ok(());
            }
        }
    }

    unsafe fn shrink(&mut self, source: &ID3D11Texture2D) -> Result<()> {
        let mut desc = D3D11_TEXTURE2D_DESC::default();
        source.GetDesc(&mut desc);
        let (w, h) = ((desc.Width >> MIP).max(1), (desc.Height >> MIP).max(1));
        if self.textures.is_none() {
            let mips = D3D11_TEXTURE2D_DESC {
                Width: desc.Width,
                Height: desc.Height,
                MipLevels: MIP + 1,
                ArraySize: 1,
                Format: desc.Format,
                SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
                Usage: D3D11_USAGE_DEFAULT,
                BindFlags: (D3D11_BIND_SHADER_RESOURCE.0 | D3D11_BIND_RENDER_TARGET.0) as u32,
                CPUAccessFlags: 0,
                MiscFlags: D3D11_RESOURCE_MISC_GENERATE_MIPS.0 as u32,
            };
            let staging = D3D11_TEXTURE2D_DESC {
                Width: w,
                Height: h,
                MipLevels: 1,
                Usage: D3D11_USAGE_STAGING,
                BindFlags: 0,
                CPUAccessFlags: D3D11_CPU_ACCESS_READ.0 as u32,
                MiscFlags: 0,
                ..mips
            };
            let (mut full, mut view, mut small) = (None, None, None);
            self.device.CreateTexture2D(&mips, None, Some(&mut full))?;
            let full = full.ok_or_else(|| anyhow::anyhow!("no texture"))?;
            self.device.CreateShaderResourceView(&full, None, Some(&mut view))?;
            self.device.CreateTexture2D(&staging, None, Some(&mut small))?;
            let (Some(view), Some(small)) = (view, small) else { bail!("no texture") };
            self.textures = Some((full, view, small));
        }
        let Some((full, view, small)) = &self.textures else { return Ok(()) };
        self.context.CopySubresourceRegion(full, 0, 0, 0, 0, source, 0, None);
        self.context.GenerateMips(view);
        self.context.CopySubresourceRegion(small, 0, 0, 0, 0, full, MIP, None);
        let mut map = D3D11_MAPPED_SUBRESOURCE::default();
        self.context.Map(small, 0, D3D11_MAP_READ, 0, Some(&mut map))?;
        let (w, h) = (w as usize, h as usize);
        let mut rgb = Vec::with_capacity(w * h * 3);
        for y in 0..h {
            let row = std::slice::from_raw_parts((map.pData as *const u8).add(y * map.RowPitch as usize), w * 4);
            for p in row.chunks_exact(4) {
                rgb.extend([p[2], p[1], p[0]]); // BGRA
            }
        }
        self.context.Unmap(small, 0);
        self.frame = Frame { w, h, rgb };
        Ok(())
    }
}

/// Needs real monitors, so run by hand: cargo test --release -- --ignored
/// Keep the mouse moving: that is what used to make a new capture come back black.
#[cfg(test)]
#[test]
#[ignore]
fn a_fresh_capture_has_a_picture() {
    use windows::Win32::UI::WindowsAndMessaging::{GetCursorPos, SetCursorPos};
    let mut missing = 0;
    for i in 0..30 {
        unsafe {
            let mut at = Default::default();
            GetCursorPos(&mut at).unwrap();
            SetCursorPos(at.x + if i % 2 == 0 { 1 } else { -1 }, at.y).unwrap();
        }
        let frames = Screens::open().unwrap().grab().unwrap();
        missing += frames.iter().filter(|f| f.rgb.iter().all(|&v| v == 0)).count();
        std::thread::sleep(Duration::from_millis(100));
    }
    assert_eq!(missing, 0, "black pictures out of 60 (a truly black wallpaper also counts)");
}
