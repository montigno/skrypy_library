class DCE_metrics():
    """
    Calculates semi-quantitative parametric maps from a 4D DCE-MRI sequence (x, y, z, t).
        TTP, iAUC, max_enhancement, Wash_In, Wash_Out

    Args:
        dce_image : (path) path of your DCE image (Nifti)
        output_dir : (path) 3D map backup folder
        tr_seconds : (int) time between 2 volumes in second
        baseline_frames : (int) number of pre-injection images for calculating the baseline signal (S0)


    Returns:
        TTP_sec : (path) Time to Peak
                         Time elapsed between the arrival of 
                             the contrast agent (or the onset of enhancement)
                             and the moment the signal reaches its maximum intensity
        Max_Enhancement : (path) Max enhancement
                                 Maximum amplitude of the signal increase relative to
                                    the baseline signal measured before the injection
        iAUC : (path) Initial Area Under the Curve
                        Integral (the total area) located beneath 
                            the signal intensity curve over a given time interval
        Max_Signal : (path) Max of the signal
        Wash_In : (path) Wash-in rate
        Wash_Out : (path) Wash-out rate

    Note:
        dependencies: Numpy, Nibabel
        GUI: no
    """
    def __init__(self, dce_image='path', output_dir='path', tr_seconds=12, baseline_frames=5, **options):
        
        import nibabel as nib
        import numpy as np
        import os

        # 1. Loading the 4D image
        img = nib.load(dce_image)
        data = img.get_fdata(dtype=np.float32) # Dimensions: (X, Y, Z, T)
        affine = img.affine
        
        if data.ndim != 4:
            raise ValueError("L'image NIfTI doit être en 4D (X, Y, Z, Temps).")
        
        nx, ny, nz, nt = data.shape
        time_array = np.arange(nt) * tr_seconds

        # Optional application of a mask
        if 'mask_path' in options:
            mask_path = options['mask_path']
            mask = nib.load(mask_path).get_fdata() > 0
        else:
            # Basic mask using thresholding of the mean signal to avoid background noise
            mask = np.mean(data, axis=-1) > (0.01 * np.max(data))
    
        # 2. Calculation of the baseline signal (S0 = mean of the initial acquisitions prior to injection)
        s0 = np.mean(data[..., :baseline_frames], axis=-1)
        # Avoid division by zero
        s0_safe = np.where(s0 == 0, 1e-6, s0)
    
        # 3. Calculation of relative enhancement: E(t) = (S(t) - S0) / S0
        # Adding an axis for broadcasting
        rel_enhancement = (data - s0[..., np.newaxis]) / s0_safe[..., np.newaxis]
        rel_enhancement[~mask] = 0
    
        # --- PARAMETER 1: Max Enhancement (Peak Relative Enhancement) ---
        max_enhancement = np.max(rel_enhancement, axis=-1)
    
        # --- PARAMETER 2: Peak Signal (Absolute maximum signal) ---
        max_signal = np.max(data, axis=-1)
        max_signal[~mask] = 0
    
        # --- PARAMETER 3: TTP (Time To Peak, in seconds) ---
        # Time index of the maximum
        peak_indices = np.argmax(rel_enhancement, axis=-1)
        ttp = peak_indices * tr_seconds
        ttp[~mask] = 0
    
        # --- PARAMETER 4: Wash-in Rate (Maximum rate of increase) ---
        # Discrete derivative between two consecutive time points
        diff_enhancement = np.diff(rel_enhancement, axis=-1) / tr_seconds
        wash_in = np.max(diff_enhancement, axis=-1)
        wash_in[~mask] = 0
    
        # --- PARAMETER 5: Wash-out Rate (Wash-out slope after the peak) ---
        # Average slope between the peak and the end of the acquisition
        end_enhancement = rel_enhancement[..., -1]
        time_to_end = (nt - 1 - peak_indices) * tr_seconds
        # Avoid division by zero if the peak is at the very last frame
        time_to_end_safe = np.where(time_to_end == 0, 1e-6, time_to_end)
        wash_out = (end_enhancement - max_enhancement) / time_to_end_safe
        wash_out[(time_to_end == 0) | (~mask)] = 0
    
        # --- PARAMETER 6: AUC / iAUC (Area Under the Curve) ---
        # Integral calculated using the trapezoidal rule on the relative enhancement curve
        # Only positive values ​​following the baseline are retained, in order to avoid negative noise
        post_contrast_curve = np.maximum(rel_enhancement[..., baseline_frames:], 0)
        post_contrast_time = time_array[baseline_frames:]
        iauc = np.trapezoid(post_contrast_curve, x=post_contrast_time, axis=-1)
        iauc[~mask] = 0
    
        # 4. Saving 3D maps in NIfTI format
        maps = {
            "Max_Enhancement": max_enhancement,
            "Max_Signal": max_signal,
            "TTP_sec": ttp,
            "Wash_In": wash_in,
            "Wash_Out": wash_out,
            "iAUC": iauc
        }
    
        self.outputs = {}
        for name, param_map in maps.items():
            out_img = nib.Nifti1Image(param_map.astype(np.float32), affine)
            out_file = os.path.join(output_dir, f"DCE_{name}.nii.gz")
            nib.save(out_img, out_file)
            self.outputs[name] = out_file
    
    def TTP_sec (self) -> None:
        return self.outputs["TTP_sec"]
    
    def Max_Enhancement(self) -> None:
        return self.outputs["Max_Enhancement"]
    
    def iAUC(self) -> None:
        return self.outputs["iAUC"]
    
    def Max_Signal(self) -> None:
        return self.outputs["Max_Signal"]
    
    def Wash_In(self) -> None:
        return self.outputs["Wash_In"]

    def Wash_Out(self) -> None:
        return self.outputs["Wash_Out"]
    
##############################################################################


class smooth_dce():
    """
    spatial smoothing (to reduce noise on a voxel-by-voxel basis) and/or 
        temporal smoothing (to smooth the enhancement curve) for DCE-MRI.

    Args:
        dce_image : (path) path of your DCE image (Nifti)
        output_file : (path) path of output file (Nifti)
        spatial_sigma : (float) spatial smoothing,
                                a value between 0.8 and 1.5 voxels is generally sufficient,
                                nter 0 to disable.
        temporal_window : (int) total number of volumes
        n_pre : (int) number of pre-contrast volumes (baseline)

    Returns:
        dce_filtered : (path) path of the smoothed DCE

    Note:
        dependencies: Numpy, Nibabel, Scipy
        GUI: no
    """
    def __init__(self, dce_image='path', output_file='path', spatial_sigma=1.0, temporal_window=5, temporal_polyorder=2):
        
        import nibabel as nib
        import numpy as np
        from scipy.ndimage import gaussian_filter
        from scipy.signal import savgol_filter
        
        img = nib.load(dce_image)
        data = img.get_fdata(dtype=np.float32)
        affine = img.affine
        
        if data.ndim != 4:
            raise ValueError("L'image NIfTI doit être en 4D (X, Y, Z, Temps).")
        
        smoothed = data.copy()
    
        # 1. Spatial smoothing (applies a Gaussian blur to each 3D volume independently)
        if spatial_sigma > 0:
            # sigma=(x, y, z, t) -> on met 0 sur l'axe temporel (le 4ème)
            smoothed = gaussian_filter(smoothed, sigma=(spatial_sigma, spatial_sigma, spatial_sigma, 0))
            
        # 2. Temporal smoothing (Savitzky-Golay filter along the time axis)
        if temporal_window > 0:
            # temporal_window must be an odd number greater than the order of the polynomial
            if temporal_window % 2 == 0:
                temporal_window += 1
            if temporal_window > temporal_polyorder:
                smoothed = savgol_filter(smoothed, window_length=temporal_window, polyorder=temporal_polyorder, axis=-1)
                
        out_img = nib.Nifti1Image(smoothed.astype(np.float32), affine)
        nib.save(out_img, output_file)
        self.out_file = output_file
                
    def dce_filtered(self) -> None:
        return self.out_file
        
##############################################################################


class BVf():
    """
    calculates the blood volume fraction (BVf) and the mean vessel size (VSI) 
    from an MGEFIDSE (Multi-Gradient Echo Free Induction Decay and Spin Echo) sequence
    acquired before and after the injection of iron particles (USPIO/SPIO)

    Args:
        MGEFIDSE_pre : (path) path of your pre-injection scan.
        MGEFIDSE_post : (path) path of your post-injection scan.
        TE : (list of float) list of Echo time (TE) of your MGEFIDSE sequence in milliseconds.
        TE_SE : (float) Spin-echo time (echo peak) in milliseconds.
        B0 : (float) magnetic field in Tesla
        delta_chi : (float by 10^-6) difference in susceptibility (in SI units, dimensionless) according to USPIO dose
        ADC_default : (float by 10^-9) mean ADC in m²/s (or load an ADC NIfTI map)
        gamma : (float by 10^8) rad / (s * T)

    Returns:
        dce_filtered : (path) path of the smoothed DCE

    Note:
        dependencies: Numpy, Nibabel, Scipy
        GUI: no
    """   
    def __init__(self, 
                 MGEFIDSE_pre='path',
                 MGEFIDSE_post='path',
                 output_dir='path',
                 TE_ms=[0.0],
                 TE_SE_ms=50.0,
                 B0 = 9.4,
                 delta_chi = 0.3,
                 ADC_default = 0.8,
                 gamma = 2.675,
                 **options):

        import numpy as np
        import nibabel as nib
        import os
        
        nii_pre = nib.load(MGEFIDSE_pre)
        nii_post = nib.load(MGEFIDSE_post)
        
        # Extraction of data arrays (X, Y, Z, N_echoes) and the affine matrix
        S_pre = nii_pre.get_fdata(dtype=np.float64)
        S_post = nii_post.get_fdata(dtype=np.float64)
        affine = nii_pre.affine
        header = nii_pre.header
        
        # Conversion of parameters
        delta_chi *= 1e-6
        ADC_default *= 1e-9
        gamma *= 1e8

        # Management of the ADC card (if provided)
        if 'ADC_path' in options:
            ADC_map = nib.load(options['ADC_path']).get_fdata(dtype=np.float64)
            # Automatic conversion from mm²/s (typical values ​​~0.0008) to m²/s for the ADC
            if np.nanmean(ADC_map[ADC_map > 0]) > 1e-5:
                ADC_map = ADC_map * 1e-6
        else:
            ADC_map = np.full(S_pre.shape[:3], ADC_default, dtype=np.float64)
           

        # Conversion of echo times into seconds
        TE_ms = np.array(TE_ms)
        TE = TE_ms * 1e-3
        TE_SE = TE_SE_ms * 1e-3
        
        # Mask based on 10% of the maximum signal of the first pre-injection echo
        mask = S_pre[..., 0] > (0.10 * np.max(S_pre[..., 0]))
        
        eps = 1e-10
        ratio = np.log(np.maximum(S_pre, eps) / np.maximum(S_post, eps))

        # Model : ln(S_pre / S_post) = dR2 * TE + dR2' * |TE - TE_SE| + C
        A = np.column_stack([
            TE,
            np.abs(TE - TE_SE),
            np.ones_like(TE)
        ])
        
        Y = ratio[mask].T  # Shape : (N_echoes, N_voxels_masqués)
        params, _, _, _ = np.linalg.lstsq(A, Y, rcond=None)
        
        dR2_vals = params[0, :]
        dR2_prime_vals = params[1, :]
        dR2_star_vals = dR2_vals + dR2_prime_vals
        
        shape_3d = S_pre.shape[:3]
        dR2_map = np.zeros(shape_3d)
        dR2_star_map = np.zeros(shape_3d)
        
        dR2_map[mask] = dR2_vals
        dR2_star_map[mask] = dR2_star_vals

        denom_suscept = gamma * delta_chi * B0
        
        # BVf in %
        BVf_map = (3.0 / (4.0 * np.pi)) * (dR2_star_map / denom_suscept) * 100.0
        BVf_map = np.clip(BVf_map, 0, 20)  # Filtering out artifacts outside the physiological range
        
        # VSI in µm
        VSI_map = np.zeros(shape_3d)
        valid_voxels = mask & (dR2_map > 1.0) & (dR2_star_map > 1.0) & (ADC_map > 0)
        
        VSI_map[valid_voxels] = (
            0.425
            * np.sqrt(ADC_map[valid_voxels] / denom_suscept)
            * ((dR2_star_map[valid_voxels] / dR2_map[valid_voxels]) ** 1.5)
        ) * 1e6
        VSI_map = np.clip(VSI_map, 0, 100)
        
        self.bvf_path = os.path.join(output_dir, "BVf_map.nii.gz")
        nib.save(nib.Nifti1Image(BVf_map.astype(np.float32), affine, header), self.bvf_path)
        self.vsi_path = os.path.join(output_dir, "VSI_map.nii.gz")
        nib.save(nib.Nifti1Image(VSI_map.astype(np.float32), affine, header), self.vsi_path)
        self.deltaR2 = os.path.join(output_dir, "DeltaR2star_map.nii.gz")
        nib.save(nib.Nifti1Image(dR2_star_map.astype(np.float32), affine, header), self.deltaR2)
        
    def BVF_map(self) -> None:
        return self.bvf_path
    
    def VSI_map(self) -> None:
        return self.vsi_path

    def DeltaR2star(self) -> None:
        return self.deltaR2
        
        
        
        
        
        
        