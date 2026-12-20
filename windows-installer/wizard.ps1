[CmdletBinding()]
param(
  [Parameter(Mandatory=$true)][string]$PayloadRoot,
  [switch]$CodexMode,
  [switch]$SmokeTest
)

$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
if ($PayloadRoot -and $PayloadRoot.Length -gt 3) {
  $PayloadRoot = $PayloadRoot.TrimEnd('\', '/')
}
Add-Type -AssemblyName PresentationFramework
Add-Type -AssemblyName PresentationCore
Add-Type -AssemblyName WindowsBase
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$script:singleInstanceMutex = $null
if (-not $SmokeTest -and $env:EMTROLY_ALLOW_MULTI_INSTANCE -ne '1') {
  $mutexName = if (-not [string]::IsNullOrWhiteSpace($env:EMTROLY_TEST_MUTEX_NAME)) {
    $env:EMTROLY_TEST_MUTEX_NAME.Trim()
  } else {
    'Local\EmTroLy-Wizard-SingleInstance'
  }
  $createdNew = $false
  $script:singleInstanceMutex = New-Object System.Threading.Mutex($true, $mutexName, [ref]$createdNew)
  if (-not $createdNew) {
    try { $script:singleInstanceMutex.Dispose() } catch { }
    $activatedExisting = $false
    try {
      if (-not ('EmTroLySingleInstanceFocus' -as [type])) {
        Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class EmTroLySingleInstanceFocus {
  public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr hWnd);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);
  public static bool ActivateExistingWindow(uint currentPid) {
    IntPtr found = IntPtr.Zero;
    EnumWindows((hWnd, lParam) => {
      uint pid;
      GetWindowThreadProcessId(hWnd, out pid);
      if (pid == currentPid || pid == 0) return true;
      if (!IsWindowVisible(hWnd) && !IsIconic(hWnd)) return true;
      var sb = new StringBuilder(256);
      if (GetWindowText(hWnd, sb, sb.Capacity) > 0) {
        string title = sb.ToString();
        if (title.StartsWith("Em Trợ Lý", StringComparison.OrdinalIgnoreCase)) {
          found = hWnd;
          return false;
        }
      }
      return true;
    }, IntPtr.Zero);
    if (found == IntPtr.Zero) return false;
    ShowWindow(found, IsIconic(found) ? 9 : 5);
    BringWindowToTop(found);
    SetForegroundWindow(found);
    return true;
  }
}
"@ -ErrorAction Stop
      }
      $activatedExisting = [EmTroLySingleInstanceFocus]::ActivateExistingWindow([uint32]$PID)
    } catch { }
    if (-not $activatedExisting -and $env:EMTROLY_SUPPRESS_SINGLE_INSTANCE_MSGBOX -ne '1') {
      [void][System.Windows.MessageBox]::Show(
        'Ứng dụng Em Trợ Lý đang mở sẵn trên màn hình. Hãy kiểm tra thanh tác vụ (Taskbar) bên dưới.',
        'Em Trợ Lý đang chạy',
        [System.Windows.MessageBoxButton]::OK,
        [System.Windows.MessageBoxImage]::Information
      )
    }
    exit 0
  }
}

function Resolve-HelperScript([string]$FileName) {
  $p = if ($PSScriptRoot) { Join-Path $PSScriptRoot $FileName } else { '' }
  if (-not $p -or -not (Test-Path -LiteralPath $p -PathType Leaf)) {
    $p = Join-Path $PayloadRoot ('windows-installer\' + $FileName)
  }
  return $p
}

$codexHelperPath = Resolve-HelperScript 'codex-cli.ps1'
. ([ScriptBlock]::Create([IO.File]::ReadAllText($codexHelperPath, [System.Text.Encoding]::UTF8)))

$manageHelperPath = Resolve-HelperScript 'manage-instance.ps1'
. ([ScriptBlock]::Create([IO.File]::ReadAllText($manageHelperPath, [System.Text.Encoding]::UTF8)))

$autoHealHelperPath = Resolve-HelperScript 'auto-heal-codex.ps1'
if (Test-Path -LiteralPath $autoHealHelperPath -PathType Leaf) {
  . ([ScriptBlock]::Create([IO.File]::ReadAllText($autoHealHelperPath, [System.Text.Encoding]::UTF8)))
}

$wizardHelperPath = Resolve-HelperScript 'wizard-helpers.ps1'
if (Test-Path -LiteralPath $wizardHelperPath -PathType Leaf) {
  . ([ScriptBlock]::Create([IO.File]::ReadAllText($wizardHelperPath, [System.Text.Encoding]::UTF8)))
}

$uiFontFamily  = 'Segoe UI'
$appVersionObj = if (Get-Command Get-EmTroLyAppVersion -ErrorAction SilentlyContinue) {
  Get-EmTroLyAppVersion -PayloadRoot $PayloadRoot
} else {
  [pscustomobject]@{ InstallerVersion = '2026.12.20.1'; Display = 'v2026.12.20.1 · OpenClaw 2026.12.12' }
}
$script:appUiSyncedOnStartup = $false
if (-not $SmokeTest -and (Get-Command Sync-EmTroLyInstalledUiIfNewer -ErrorAction SilentlyContinue)) {
  try { $script:appUiSyncedOnStartup = [bool](Sync-EmTroLyInstalledUiIfNewer -PayloadRoot $PayloadRoot) } catch { $script:appUiSyncedOnStartup = $false }
}
$script:autoOpenClawUpgradeChecked = $false

$xamlText = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Em Trợ Lý - Cài đặt"
        Width="1100" Height="820"
        MinWidth="1020" MinHeight="740"
        WindowStartupLocation="CenterScreen"
        Background="#F1F5F9"
        FontFamily="Segoe UI"
        FontSize="13.5"
        Foreground="#0F172A"
        UseLayoutRounding="True"
        SnapsToDevicePixels="True"
        TextOptions.TextFormattingMode="Display"
        TextOptions.TextRenderingMode="ClearType">

  <Window.Resources>
    <SolidColorBrush x:Key="BgCanvas" Color="#F1F5F9"/>
    <SolidColorBrush x:Key="BgCard" Color="#FFFFFF"/>
    <SolidColorBrush x:Key="BgSubtle" Color="#F8FAFC"/>
    <SolidColorBrush x:Key="BgInfo" Color="#EFF6FF"/>
    <SolidColorBrush x:Key="BgSuccess" Color="#ECFDF5"/>
    <SolidColorBrush x:Key="BgWarn" Color="#FFFBEB"/>
    <SolidColorBrush x:Key="BgDanger" Color="#FEF2F2"/>
    <SolidColorBrush x:Key="BorderBrushLight" Color="#E2E8F0"/>
    <SolidColorBrush x:Key="BorderBrushInfo" Color="#BFDBFE"/>
    <SolidColorBrush x:Key="BorderBrushDanger" Color="#FECACA"/>
    <SolidColorBrush x:Key="PrimaryBrush" Color="#2563EB"/>
    <SolidColorBrush x:Key="PrimaryHover" Color="#1D4ED8"/>
    <SolidColorBrush x:Key="DangerBrush" Color="#DC2626"/>
    <SolidColorBrush x:Key="DangerHover" Color="#B91C1C"/>
    <SolidColorBrush x:Key="SuccessBrush" Color="#059669"/>
    <SolidColorBrush x:Key="WarnBrush" Color="#D97706"/>
    <SolidColorBrush x:Key="TextMain" Color="#0F172A"/>
    <SolidColorBrush x:Key="TextSub" Color="#64748B"/>

    <!-- Modern Slim ScrollBar (replaces legacy Windows gray scrollbar) -->
    <Style x:Key="SlimScrollThumb" TargetType="Thumb">
      <Setter Property="OverridesDefaultStyle" Value="True"/>
      <Setter Property="IsTabStop" Value="False"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="Thumb">
            <Border x:Name="thumbBd" Background="#CBD5E1" CornerRadius="4" Margin="2,1"/>
            <ControlTemplate.Triggers>
              <Trigger Property="IsMouseOver" Value="True">
                <Setter TargetName="thumbBd" Property="Background" Value="#94A3B8"/>
              </Trigger>
              <Trigger Property="IsDragging" Value="True">
                <Setter TargetName="thumbBd" Property="Background" Value="#64748B"/>
              </Trigger>
            </ControlTemplate.Triggers>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>

    <Style TargetType="ScrollBar">
      <Setter Property="Stylus.IsPressAndHoldEnabled" Value="False"/>
      <Setter Property="Stylus.IsFlicksEnabled" Value="False"/>
      <Setter Property="Background" Value="Transparent"/>
      <Setter Property="Width" Value="10"/>
      <Setter Property="MinWidth" Value="10"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="ScrollBar">
            <Grid Background="Transparent">
              <Track x:Name="PART_Track" IsDirectionReversed="True">
                <Track.Thumb>
                  <Thumb Style="{StaticResource SlimScrollThumb}"/>
                </Track.Thumb>
              </Track>
            </Grid>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
      <Style.Triggers>
        <Trigger Property="Orientation" Value="Horizontal">
          <Setter Property="Width" Value="Auto"/>
          <Setter Property="Height" Value="10"/>
          <Setter Property="MinHeight" Value="10"/>
          <Setter Property="Template">
            <Setter.Value>
              <ControlTemplate TargetType="ScrollBar">
                <Grid Background="Transparent">
                  <Track x:Name="PART_Track" IsDirectionReversed="False">
                    <Track.Thumb>
                      <Thumb Style="{StaticResource SlimScrollThumb}"/>
                    </Track.Thumb>
                  </Track>
                </Grid>
              </ControlTemplate>
            </Setter.Value>
          </Setter>
        </Trigger>
      </Style.Triggers>
    </Style>

    <!-- Elevated Clean Surface Card -->
    <Style x:Key="CardBorder" TargetType="Border">
      <Setter Property="Background" Value="{StaticResource BgCard}"/>
      <Setter Property="BorderBrush" Value="{StaticResource BorderBrushLight}"/>
      <Setter Property="BorderThickness" Value="1"/>
      <Setter Property="CornerRadius" Value="12"/>
      <Setter Property="Padding" Value="20,16"/>
      <Setter Property="Effect">
        <Setter.Value>
          <DropShadowEffect Color="#0F172A" BlurRadius="10" ShadowDepth="1" Direction="270" Opacity="0.03"/>
        </Setter.Value>
      </Setter>
    </Style>

    <!-- Uniform 38px Buttons -->
    <Style x:Key="PrimaryBtn" TargetType="Button">
      <Setter Property="Background" Value="{StaticResource PrimaryBrush}"/>
      <Setter Property="Foreground" Value="White"/>
      <Setter Property="FontFamily" Value="Segoe UI"/>
      <Setter Property="FontSize" Value="13"/>
      <Setter Property="FontWeight" Value="SemiBold"/>
      <Setter Property="Padding" Value="16,0"/>
      <Setter Property="Height" Value="38"/>
      <Setter Property="Cursor" Value="Hand"/>
      <Setter Property="BorderThickness" Value="0"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="Button">
            <Border x:Name="bd" Background="{TemplateBinding Background}" CornerRadius="8" Padding="{TemplateBinding Padding}">
              <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
            </Border>
            <ControlTemplate.Triggers>
              <Trigger Property="IsMouseOver" Value="True">
                <Setter TargetName="bd" Property="Background" Value="{StaticResource PrimaryHover}"/>
              </Trigger>
              <Trigger Property="IsEnabled" Value="False">
                <Setter TargetName="bd" Property="Opacity" Value="0.48"/>
              </Trigger>
            </ControlTemplate.Triggers>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>

    <Style x:Key="SecondaryBtn" TargetType="Button">
      <Setter Property="Background" Value="{StaticResource BgCard}"/>
      <Setter Property="Foreground" Value="#1E293B"/>
      <Setter Property="BorderBrush" Value="#CBD5E1"/>
      <Setter Property="BorderThickness" Value="1"/>
      <Setter Property="FontFamily" Value="Segoe UI"/>
      <Setter Property="FontSize" Value="13"/>
      <Setter Property="FontWeight" Value="SemiBold"/>
      <Setter Property="Padding" Value="14,0"/>
      <Setter Property="Height" Value="38"/>
      <Setter Property="Cursor" Value="Hand"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="Button">
            <Border x:Name="bd" Background="{TemplateBinding Background}" BorderBrush="{TemplateBinding BorderBrush}" BorderThickness="{TemplateBinding BorderThickness}" CornerRadius="8" Padding="{TemplateBinding Padding}">
              <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
            </Border>
            <ControlTemplate.Triggers>
              <Trigger Property="IsMouseOver" Value="True">
                <Setter TargetName="bd" Property="Background" Value="#F8FAFC"/>
                <Setter TargetName="bd" Property="BorderBrush" Value="#94A3B8"/>
              </Trigger>
              <Trigger Property="IsEnabled" Value="False">
                <Setter TargetName="bd" Property="Opacity" Value="0.45"/>
              </Trigger>
            </ControlTemplate.Triggers>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>

    <Style x:Key="SoftAccentBtn" TargetType="Button" BasedOn="{StaticResource SecondaryBtn}">
      <Setter Property="Background" Value="{StaticResource BgInfo}"/>
      <Setter Property="Foreground" Value="{StaticResource PrimaryBrush}"/>
      <Setter Property="BorderBrush" Value="{StaticResource BorderBrushInfo}"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="Button">
            <Border x:Name="bd" Background="{TemplateBinding Background}" BorderBrush="{TemplateBinding BorderBrush}" BorderThickness="{TemplateBinding BorderThickness}" CornerRadius="8" Padding="{TemplateBinding Padding}">
              <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
            </Border>
            <ControlTemplate.Triggers>
              <Trigger Property="IsMouseOver" Value="True">
                <Setter TargetName="bd" Property="Background" Value="#DBEAFE"/>
                <Setter TargetName="bd" Property="BorderBrush" Value="#93C5FD"/>
              </Trigger>
              <Trigger Property="IsEnabled" Value="False">
                <Setter TargetName="bd" Property="Opacity" Value="0.45"/>
              </Trigger>
            </ControlTemplate.Triggers>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>

    <Style x:Key="SoftDangerBtn" TargetType="Button" BasedOn="{StaticResource SecondaryBtn}">
      <Setter Property="Background" Value="{StaticResource BgDanger}"/>
      <Setter Property="Foreground" Value="{StaticResource DangerBrush}"/>
      <Setter Property="BorderBrush" Value="{StaticResource BorderBrushDanger}"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="Button">
            <Border x:Name="bd" Background="{TemplateBinding Background}" BorderBrush="{TemplateBinding BorderBrush}" BorderThickness="{TemplateBinding BorderThickness}" CornerRadius="8" Padding="{TemplateBinding Padding}">
              <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
            </Border>
            <ControlTemplate.Triggers>
              <Trigger Property="IsMouseOver" Value="True">
                <Setter TargetName="bd" Property="Background" Value="#FEE2E2"/>
                <Setter TargetName="bd" Property="BorderBrush" Value="#FCA5A5"/>
              </Trigger>
              <Trigger Property="IsEnabled" Value="False">
                <Setter TargetName="bd" Property="Opacity" Value="0.45"/>
              </Trigger>
            </ControlTemplate.Triggers>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>

    <Style x:Key="DangerBtn" TargetType="Button" BasedOn="{StaticResource PrimaryBtn}">
      <Setter Property="Background" Value="{StaticResource DangerBrush}"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="Button">
            <Border x:Name="bd" Background="{TemplateBinding Background}" CornerRadius="8" Padding="{TemplateBinding Padding}">
              <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
            </Border>
            <ControlTemplate.Triggers>
              <Trigger Property="IsMouseOver" Value="True">
                <Setter TargetName="bd" Property="Background" Value="{StaticResource DangerHover}"/>
              </Trigger>
              <Trigger Property="IsEnabled" Value="False">
                <Setter TargetName="bd" Property="Opacity" Value="0.48"/>
              </Trigger>
            </ControlTemplate.Triggers>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>

    <!-- Sidebar Nav Button with Left Active Accent Bar -->
    <Style x:Key="NavBtn" TargetType="Button">
      <Setter Property="Background" Value="Transparent"/>
      <Setter Property="Foreground" Value="#334155"/>
      <Setter Property="FontFamily" Value="Segoe UI"/>
      <Setter Property="FontSize" Value="13.5"/>
      <Setter Property="FontWeight" Value="Medium"/>
      <Setter Property="Height" Value="40"/>
      <Setter Property="HorizontalContentAlignment" Value="Left"/>
      <Setter Property="Padding" Value="12,0"/>
      <Setter Property="Cursor" Value="Hand"/>
      <Setter Property="BorderThickness" Value="0"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="Button">
            <Border x:Name="bd" Background="{TemplateBinding Background}" CornerRadius="8">
              <Grid>
                <Border x:Name="activeBar" Width="3.5" Height="20" CornerRadius="2" Background="#2563EB" HorizontalAlignment="Left" VerticalAlignment="Center" Margin="3,0,0,0" Visibility="Collapsed"/>
                <ContentPresenter Margin="{TemplateBinding Padding}" HorizontalAlignment="{TemplateBinding HorizontalContentAlignment}" VerticalAlignment="Center"/>
              </Grid>
            </Border>
            <ControlTemplate.Triggers>
              <Trigger Property="IsMouseOver" Value="True">
                <Setter TargetName="bd" Property="Background" Value="#F1F5F9"/>
              </Trigger>
              <Trigger Property="FontWeight" Value="Bold">
                <Setter TargetName="bd" Property="Background" Value="#EFF6FF"/>
                <Setter TargetName="activeBar" Property="Visibility" Value="Visible"/>
              </Trigger>
              <Trigger Property="IsEnabled" Value="False">
                <Setter TargetName="bd" Property="Opacity" Value="0.45"/>
              </Trigger>
            </ControlTemplate.Triggers>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>

    <!-- Uniform 36px Rounded TextBox & PasswordBox -->
    <Style x:Key="ModernInput" TargetType="TextBox">
      <Setter Property="FontFamily" Value="Segoe UI"/>
      <Setter Property="FontSize" Value="13.5"/>
      <Setter Property="Foreground" Value="{StaticResource TextMain}"/>
      <Setter Property="Background" Value="#FFFFFF"/>
      <Setter Property="BorderBrush" Value="#CBD5E1"/>
      <Setter Property="BorderThickness" Value="1"/>
      <Setter Property="Height" Value="36"/>
      <Setter Property="Padding" Value="11,0"/>
      <Setter Property="VerticalContentAlignment" Value="Center"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="TextBox">
            <Border x:Name="bd" Background="{TemplateBinding Background}" BorderBrush="{TemplateBinding BorderBrush}" BorderThickness="{TemplateBinding BorderThickness}" CornerRadius="8">
              <ScrollViewer x:Name="PART_ContentHost" Margin="2,0" VerticalAlignment="Center" HorizontalScrollBarVisibility="Hidden" VerticalScrollBarVisibility="Disabled"/>
            </Border>
            <ControlTemplate.Triggers>
              <Trigger Property="IsMouseOver" Value="True">
                <Setter TargetName="bd" Property="BorderBrush" Value="#94A3B8"/>
              </Trigger>
              <Trigger Property="IsFocused" Value="True">
                <Setter TargetName="bd" Property="BorderBrush" Value="#2563EB"/>
                <Setter TargetName="bd" Property="BorderThickness" Value="1.5"/>
              </Trigger>
            </ControlTemplate.Triggers>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>

    <Style x:Key="ModernMultilineInput" TargetType="TextBox">
      <Setter Property="FontFamily" Value="Segoe UI"/>
      <Setter Property="FontSize" Value="13.5"/>
      <Setter Property="Foreground" Value="{StaticResource TextMain}"/>
      <Setter Property="Background" Value="#FFFFFF"/>
      <Setter Property="BorderBrush" Value="#CBD5E1"/>
      <Setter Property="BorderThickness" Value="1"/>
      <Setter Property="Padding" Value="10,8"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="TextBox">
            <Border x:Name="bd" Background="{TemplateBinding Background}" BorderBrush="{TemplateBinding BorderBrush}" BorderThickness="{TemplateBinding BorderThickness}" CornerRadius="8" Padding="2">
              <ScrollViewer x:Name="PART_ContentHost" Margin="0"/>
            </Border>
            <ControlTemplate.Triggers>
              <Trigger Property="IsFocused" Value="True">
                <Setter TargetName="bd" Property="BorderBrush" Value="#2563EB"/>
                <Setter TargetName="bd" Property="BorderThickness" Value="1.5"/>
              </Trigger>
            </ControlTemplate.Triggers>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>

    <Style x:Key="ModernPassword" TargetType="PasswordBox">
      <Setter Property="FontFamily" Value="Segoe UI"/>
      <Setter Property="FontSize" Value="13.5"/>
      <Setter Property="Foreground" Value="{StaticResource TextMain}"/>
      <Setter Property="Background" Value="#FFFFFF"/>
      <Setter Property="BorderBrush" Value="#CBD5E1"/>
      <Setter Property="BorderThickness" Value="1"/>
      <Setter Property="Height" Value="36"/>
      <Setter Property="Padding" Value="11,0"/>
      <Setter Property="VerticalContentAlignment" Value="Center"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="PasswordBox">
            <Border x:Name="bd" Background="{TemplateBinding Background}" BorderBrush="{TemplateBinding BorderBrush}" BorderThickness="{TemplateBinding BorderThickness}" CornerRadius="8">
              <ScrollViewer x:Name="PART_ContentHost" Margin="2,0" VerticalAlignment="Center" HorizontalScrollBarVisibility="Hidden" VerticalScrollBarVisibility="Disabled"/>
            </Border>
            <ControlTemplate.Triggers>
              <Trigger Property="IsMouseOver" Value="True">
                <Setter TargetName="bd" Property="BorderBrush" Value="#94A3B8"/>
              </Trigger>
              <Trigger Property="IsFocused" Value="True">
                <Setter TargetName="bd" Property="BorderBrush" Value="#2563EB"/>
                <Setter TargetName="bd" Property="BorderThickness" Value="1.5"/>
              </Trigger>
            </ControlTemplate.Triggers>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>

    <!-- Clean White Rounded ComboBox (replaces square gray Windows 7 ComboBox) -->
    <ControlTemplate x:Key="ModernComboToggle" TargetType="ToggleButton">
      <Grid Background="Transparent">
        <Grid.ColumnDefinitions>
          <ColumnDefinition Width="*"/>
          <ColumnDefinition Width="34"/>
        </Grid.ColumnDefinitions>
        <Border x:Name="bd" Grid.ColumnSpan="2" Background="#FFFFFF" BorderBrush="#CBD5E1" BorderThickness="1" CornerRadius="8"/>
        <Path Grid.Column="1" Data="M 0,0 L 4.5,4.5 L 9,0" Stroke="#475569" StrokeThickness="1.8" StrokeStartLineCap="Round" StrokeEndLineCap="Round" StrokeLineJoin="Round" HorizontalAlignment="Center" VerticalAlignment="Center"/>
      </Grid>
      <ControlTemplate.Triggers>
        <Trigger Property="IsMouseOver" Value="True">
          <Setter TargetName="bd" Property="BorderBrush" Value="#94A3B8"/>
        </Trigger>
        <Trigger Property="IsChecked" Value="True">
          <Setter TargetName="bd" Property="BorderBrush" Value="#2563EB"/>
          <Setter TargetName="bd" Property="BorderThickness" Value="1.5"/>
        </Trigger>
      </ControlTemplate.Triggers>
    </ControlTemplate>

    <Style x:Key="ModernComboBox" TargetType="ComboBox">
      <Setter Property="FontFamily" Value="Segoe UI"/>
      <Setter Property="FontSize" Value="13.5"/>
      <Setter Property="Foreground" Value="{StaticResource TextMain}"/>
      <Setter Property="Height" Value="38"/>
      <Setter Property="SnapsToDevicePixels" Value="True"/>
      <Setter Property="ScrollViewer.HorizontalScrollBarVisibility" Value="Disabled"/>
      <Setter Property="ScrollViewer.VerticalScrollBarVisibility" Value="Auto"/>
      <Setter Property="ItemContainerStyle">
        <Setter.Value>
          <Style TargetType="ComboBoxItem">
            <Setter Property="FontFamily" Value="Segoe UI"/>
            <Setter Property="FontSize" Value="13"/>
            <Setter Property="Padding" Value="12,8"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Template">
              <Setter.Value>
                <ControlTemplate TargetType="ComboBoxItem">
                  <Border x:Name="itemBd" Background="Transparent" CornerRadius="6" Padding="{TemplateBinding Padding}" Margin="3,1">
                    <ContentPresenter VerticalAlignment="Center"/>
                  </Border>
                  <ControlTemplate.Triggers>
                    <Trigger Property="IsHighlighted" Value="True">
                      <Setter TargetName="itemBd" Property="Background" Value="#EFF6FF"/>
                      <Setter Property="Foreground" Value="#1D4ED8"/>
                    </Trigger>
                    <Trigger Property="IsSelected" Value="True">
                      <Setter Property="FontWeight" Value="SemiBold"/>
                    </Trigger>
                  </ControlTemplate.Triggers>
                </ControlTemplate>
              </Setter.Value>
            </Setter>
          </Style>
        </Setter.Value>
      </Setter>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="ComboBox">
            <Grid>
              <ToggleButton x:Name="ToggleButton" Template="{StaticResource ModernComboToggle}" Focusable="False" ClickMode="Press" IsChecked="{Binding IsDropDownOpen, Mode=TwoWay, RelativeSource={RelativeSource TemplatedParent}}"/>
              <ContentPresenter x:Name="ContentSite" IsHitTestVisible="False" Content="{TemplateBinding SelectionBoxItem}" ContentTemplate="{TemplateBinding SelectionBoxItemTemplate}" ContentTemplateSelector="{TemplateBinding ItemTemplateSelector}" Margin="13,0,34,0" VerticalAlignment="Center" HorizontalAlignment="Left"/>
              <Popup x:Name="Popup" Placement="Bottom" IsOpen="{TemplateBinding IsDropDownOpen}" AllowsTransparency="True" Focusable="False" PopupAnimation="Fade">
                <Grid x:Name="DropDown" SnapsToDevicePixels="True" MinWidth="{TemplateBinding ActualWidth}" MaxHeight="{TemplateBinding MaxDropDownHeight}" Margin="0,4,0,0">
                  <Border Background="#FFFFFF" BorderBrush="#CBD5E1" BorderThickness="1" CornerRadius="8" Padding="2,4">
                    <ScrollViewer SnapsToDevicePixels="True">
                      <StackPanel IsItemsHost="True" KeyboardNavigation.DirectionalNavigation="Contained"/>
                    </ScrollViewer>
                  </Border>
                </Grid>
              </Popup>
            </Grid>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>

    <!-- Rounded Modern ProgressBar -->
    <Style x:Key="ModernProgressBar" TargetType="ProgressBar">
      <Setter Property="Height" Value="10"/>
      <Setter Property="Foreground" Value="#2563EB"/>
      <Setter Property="Background" Value="#DBEAFE"/>
      <Setter Property="BorderThickness" Value="0"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="ProgressBar">
            <Grid x:Name="TemplateRoot" SnapsToDevicePixels="True">
              <Border Background="{TemplateBinding Background}" CornerRadius="5"/>
              <Border x:Name="PART_Track"/>
              <Decorator x:Name="PART_Indicator" HorizontalAlignment="Left">
                <Border Background="{TemplateBinding Foreground}" CornerRadius="5"/>
              </Decorator>
            </Grid>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>

    <Style x:Key="FieldLabel" TargetType="TextBlock">
      <Setter Property="FontFamily" Value="Segoe UI"/>
      <Setter Property="FontSize" Value="12.5"/>
      <Setter Property="FontWeight" Value="SemiBold"/>
      <Setter Property="Foreground" Value="#334155"/>
      <Setter Property="Margin" Value="0,0,0,6"/>
    </Style>

    <Style x:Key="SidebarGroupHeader" TargetType="TextBlock">
      <Setter Property="FontFamily" Value="Segoe UI"/>
      <Setter Property="FontSize" Value="10.5"/>
      <Setter Property="FontWeight" Value="Bold"/>
      <Setter Property="Foreground" Value="#94A3B8"/>
      <Setter Property="Margin" Value="10,12,0,5"/>
    </Style>
  </Window.Resources>

  <Grid>
    <Grid.ColumnDefinitions>
      <ColumnDefinition Width="238"/>
      <ColumnDefinition Width="*"/>
    </Grid.ColumnDefinitions>

    <!-- LEFT SIDEBAR (Clean, Vector-Icon Equipped, Executive Brand Header) -->
    <Border Grid.Column="0" Background="#FFFFFF" BorderBrush="#E2E8F0" BorderThickness="0,0,1,0">
      <DockPanel LastChildFill="True" Margin="13,14,13,13">
        <!-- Executive Brand Header -->
        <Border DockPanel.Dock="Top" Background="#FFFFFF" BorderBrush="#CBD5E1" BorderThickness="1" CornerRadius="12" Margin="0,0,0,10" SnapsToDevicePixels="True">
          <Border.Effect>
            <DropShadowEffect Color="#0F172A" BlurRadius="10" ShadowDepth="2" Direction="270" Opacity="0.05"/>
          </Border.Effect>
          <StackPanel>
            <Border Background="#FFFFFF" CornerRadius="11,11,0,0" Padding="11,13,11,12">
              <Image x:Name="LogoImage" MaxHeight="27" Stretch="Uniform" HorizontalAlignment="Center" VerticalAlignment="Center" SnapsToDevicePixels="True" RenderOptions.BitmapScalingMode="HighQuality"/>
            </Border>
            <Border Height="1" Background="#E2E8F0"/>
            <Border Background="#F8FAFC" CornerRadius="0,0,11,11" Padding="11,8,11,9">
              <StackPanel>
                <DockPanel>
                  <Border DockPanel.Dock="Right" Background="#EFF6FF" BorderBrush="#BFDBFE" BorderThickness="1" CornerRadius="6" Padding="6,1.5" VerticalAlignment="Center">
                    <TextBlock Text="AI SUITE" FontSize="9.5" FontWeight="Bold" Foreground="#1D4ED8"/>
                  </Border>
                  <TextBlock Text="Em Trợ Lý" FontSize="15" FontWeight="Bold" Foreground="#0F172A" VerticalAlignment="Center"/>
                </DockPanel>
                <TextBlock Text="Telegram · Zalo · Codex CLI" FontSize="11" Foreground="#64748B" Margin="0,2,0,0"/>
              </StackPanel>
            </Border>
          </StackPanel>
        </Border>

        <!-- Compact Unified Bottom Status & License Card (No Red Reset Clutter) -->
        <Border DockPanel.Dock="Bottom" Background="#F8FAFC" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="11" Padding="11,9" Margin="0,10,0,0">
          <StackPanel>
            <Grid Margin="0,0,0,4">
              <Grid.ColumnDefinitions>
                <ColumnDefinition Width="*"/>
                <ColumnDefinition Width="Auto"/>
              </Grid.ColumnDefinitions>
              <Border x:Name="SidebarLicensePill" Grid.Column="0" Background="Transparent" BorderBrush="Transparent" BorderThickness="0" Padding="0" Cursor="Hand" ToolTip="Bấm để đổi khóa kích hoạt bản quyền" Visibility="Collapsed">
                <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
                  <Ellipse Width="7.5" Height="7.5" Fill="#10B981" VerticalAlignment="Center" Margin="0,0,6,0"/>
                  <TextBlock Text="Bản quyền: Đã kích hoạt" FontSize="11.5" FontWeight="SemiBold" Foreground="#0F172A" VerticalAlignment="Center" TextTrimming="CharacterEllipsis"/>
                </StackPanel>
              </Border>
              <Button x:Name="SidebarSignOutLicenseBtn" Grid.Column="1" Background="Transparent" BorderThickness="0" Cursor="Hand" Content="Thoát" FontSize="11" FontWeight="SemiBold" Foreground="#DC2626" Padding="6,0,0,0" VerticalAlignment="Center" Visibility="Collapsed" ToolTip="Thoát bản quyền giao diện (bắt buộc nhập lại Token codex.anhlaptrinh.vn, không dừng bot đang chạy)"/>
            </Grid>

            <Border x:Name="SidebarStatusPill" Background="Transparent" BorderBrush="Transparent" BorderThickness="0" CornerRadius="6" Padding="0,1" Margin="0,0,0,2">
              <StackPanel Orientation="Horizontal">
                <Ellipse x:Name="SidebarStatusDot" Width="7" Height="7" Fill="#94A3B8" VerticalAlignment="Center" Margin="0.5,0,6.5,0"/>
                <TextBlock x:Name="SidebarStatusText" Text="Chưa cài đặt" FontSize="11" FontWeight="Medium" Foreground="#475569" VerticalAlignment="Center"/>
              </StackPanel>
            </Border>

            <Border x:Name="SidebarZaloPill" Background="#ECFDF5" BorderBrush="#A7F3D0" BorderThickness="1" CornerRadius="6" Padding="8,3" Margin="0,3,0,4" Cursor="Hand" Visibility="Collapsed">
              <StackPanel Orientation="Horizontal">
                <Border x:Name="SidebarZaloIconCircle" Width="13" Height="13" CornerRadius="6.5" Background="#10B981" VerticalAlignment="Center" Margin="0,0,6,0">
                  <Grid>
                    <Path x:Name="SidebarZaloCheckIcon" Data="M 2.8,6.8 L 5.4,9.2 L 10.2,4" Stroke="#FFFFFF" StrokeThickness="1.8" StrokeStartLineCap="Round" StrokeEndLineCap="Round" StrokeLineJoin="Round"/>
                    <Ellipse x:Name="SidebarZaloPendingDot" Width="4.5" Height="4.5" Fill="#FFFFFF" HorizontalAlignment="Center" VerticalAlignment="Center" Visibility="Collapsed"/>
                  </Grid>
                </Border>
                <TextBlock x:Name="SidebarZaloText" Text="Zalo: Đã kết nối" FontSize="11" FontWeight="Bold" Foreground="#065F46" VerticalAlignment="Center"/>
              </StackPanel>
            </Border>

            <Border Height="1" Background="#E2E8F0" Margin="0,3,0,5"/>
            <Grid>
              <Grid.ColumnDefinitions>
                <ColumnDefinition Width="*"/>
                <ColumnDefinition Width="Auto"/>
              </Grid.ColumnDefinitions>
              <TextBlock x:Name="VersionText" Grid.Column="0" Text="v2026.12.20.1" FontSize="10.5" Foreground="#64748B" VerticalAlignment="Center" TextTrimming="CharacterEllipsis"/>
              <Button x:Name="SidebarUpdateLinkBtn" Grid.Column="1" Background="Transparent" BorderThickness="0" Cursor="Hand" Content="Kiểm tra bản mới" FontSize="10.5" FontWeight="SemiBold" Foreground="#2563EB" Padding="6,0,0,0" VerticalAlignment="Center" ToolTip="Kiểm tra phiên bản mới trên GitHub và cập nhật tự động"/>
            </Grid>
          </StackPanel>
        </Border>

        <!-- Grouped Vector-Icon Navigation Menu -->
        <StackPanel>
          <TextBlock Style="{StaticResource SidebarGroupHeader}" Text="TRIỂN KHAI &amp; QUẢN LÝ" Margin="8,4,0,4"/>
          <Button x:Name="NavHomeBtn" Style="{StaticResource NavBtn}" Height="38" Margin="0,0,0,2">
            <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
              <Path Data="M 2.5,8.5 L 8,3.5 L 13.5,8.5 M 4.2,7.2 L 4.2,13.5 L 11.8,13.5 L 11.8,7.2" Stroke="{Binding Foreground, RelativeSource={RelativeSource AncestorType=Button}}" StrokeThickness="1.5" StrokeStartLineCap="Round" StrokeEndLineCap="Round" StrokeLineJoin="Round" Width="15" Height="15" Stretch="Uniform" VerticalAlignment="Center" Margin="2,0,9,0"/>
              <TextBlock x:Name="NavHomeLabel" Text="Cài đặt nhanh" VerticalAlignment="Center"/>
            </StackPanel>
          </Button>
          <Button x:Name="NavModularBtn" Style="{StaticResource NavBtn}" Height="38" Margin="0,0,0,2">
            <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
              <Path Data="M 2.5,4.5 L 13.5,4.5 M 2.5,8.5 L 13.5,8.5 M 2.5,12.5 L 13.5,12.5" Stroke="{Binding Foreground, RelativeSource={RelativeSource AncestorType=Button}}" StrokeThickness="1.6" StrokeStartLineCap="Round" StrokeEndLineCap="Round" Width="15" Height="15" Stretch="Uniform" VerticalAlignment="Center" Margin="2,0,9,0"/>
              <TextBlock Text="Cài từng phần (Lõi)" VerticalAlignment="Center"/>
            </StackPanel>
          </Button>
          <Button x:Name="NavStoreBtn" Style="{StaticResource NavBtn}" Height="38" HorizontalContentAlignment="Stretch" Margin="0,0,0,2">
            <DockPanel LastChildFill="True">
              <Border DockPanel.Dock="Right" Background="#DBEAFE" CornerRadius="6" Padding="5.5,1" Margin="6,0,0,0" VerticalAlignment="Center">
                <TextBlock Text="MỚI" FontSize="9" FontWeight="Bold" Foreground="#1D4ED8"/>
              </Border>
              <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
                <Path Data="M 2.5,2.5 L 7,2.5 L 7,7 L 2.5,7 Z M 9,2.5 L 13.5,2.5 L 13.5,7 L 9,7 Z M 2.5,9 L 7,9 L 7,13.5 L 2.5,13.5 Z M 9,9 L 13.5,9 L 13.5,13.5 L 9,13.5 Z" Stroke="{Binding Foreground, RelativeSource={RelativeSource AncestorType=Button}}" StrokeThickness="1.4" StrokeLineJoin="Round" Width="14.5" Height="14.5" Stretch="Uniform" VerticalAlignment="Center" Margin="2,0,9,0"/>
                <TextBlock Text="Kho ứng dụng" VerticalAlignment="Center"/>
              </StackPanel>
            </DockPanel>
          </Button>
          <Button x:Name="NavSkillsBtn" Style="{StaticResource NavBtn}" Height="38" HorizontalContentAlignment="Stretch" Margin="0,0,0,2">
            <DockPanel LastChildFill="True">
              <Border DockPanel.Dock="Right" Background="#DCFCE7" CornerRadius="6" Padding="5.5,1" Margin="6,0,0,0" VerticalAlignment="Center">
                <TextBlock Text="1 CHẠM" FontSize="8.8" FontWeight="Bold" Foreground="#047857"/>
              </Border>
              <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
                <Path Data="M 8.8,1.8 L 3.4,8.8 L 7.6,8.8 L 7.0,14.2 L 12.6,7.2 L 8.4,7.2 Z" Stroke="{Binding Foreground, RelativeSource={RelativeSource AncestorType=Button}}" StrokeThickness="1.45" StrokeLineJoin="Round" Width="14.5" Height="14.5" Stretch="Uniform" VerticalAlignment="Center" Margin="2,0,9,0"/>
                <TextBlock Text="Kho Skill" VerticalAlignment="Center"/>
              </StackPanel>
            </DockPanel>
          </Button>
          <Button x:Name="NavConfigBtn" Style="{StaticResource NavBtn}" Height="38" Margin="0,0,0,3">
            <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
              <Path Data="M 8,2 A 6,6 0 1,1 7.99,2 M 5.3,8.1 L 7.2,10 L 10.8,6.2" Stroke="{Binding Foreground, RelativeSource={RelativeSource AncestorType=Button}}" StrokeThickness="1.5" StrokeStartLineCap="Round" StrokeEndLineCap="Round" StrokeLineJoin="Round" Width="15" Height="15" Stretch="Uniform" VerticalAlignment="Center" Margin="2,0,9,0"/>
              <TextBlock x:Name="NavConfigLabel" Text="Tiến trình cài đặt" VerticalAlignment="Center"/>
            </StackPanel>
          </Button>

          <Border Height="1" Background="#F1F5F9" Margin="6,6,6,2"/>
          <TextBlock Style="{StaticResource SidebarGroupHeader}" Text="CÔNG CỤ &amp; HỆ THỐNG" Margin="8,8,0,4"/>
          <Button x:Name="NavCodexBtn" Style="{StaticResource NavBtn}" Height="38" Margin="0,0,0,2">
            <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
              <Path Data="M 2.5,3.5 L 13.5,3.5 L 13.5,12.5 L 2.5,12.5 Z M 5,6.2 L 7.4,8 L 5,9.8 M 8.4,10 L 11,10" Stroke="{Binding Foreground, RelativeSource={RelativeSource AncestorType=Button}}" StrokeThickness="1.45" StrokeStartLineCap="Round" StrokeEndLineCap="Round" StrokeLineJoin="Round" Width="15" Height="15" Stretch="Uniform" VerticalAlignment="Center" Margin="2,0,9,0"/>
              <TextBlock Text="Công cụ Codex CLI" VerticalAlignment="Center"/>
            </StackPanel>
          </Button>
          <Button x:Name="NavDiagBtn" Style="{StaticResource NavBtn}" Height="38">
            <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
              <Path Data="M 3,4.5 L 13,4.5 M 3,8 L 13,8 M 3,11.5 L 13,11.5 M 6,3 L 6,6 M 10.5,6.5 L 10.5,9.5 M 7,10 L 7,13" Stroke="{Binding Foreground, RelativeSource={RelativeSource AncestorType=Button}}" StrokeThickness="1.45" StrokeStartLineCap="Round" Width="15" Height="15" Stretch="Uniform" VerticalAlignment="Center" Margin="2,0,9,0"/>
              <TextBlock Text="Hệ thống &amp; Hỗ trợ" VerticalAlignment="Center"/>
            </StackPanel>
          </Button>
        </StackPanel>
      </DockPanel>
    </Border>

    <!-- RIGHT WORKSPACE -->
    <DockPanel Grid.Column="1" LastChildFill="True">
      <!-- Slim 54px Top Header (Clean, Focused, No Duplicate Codex Button) -->
      <Border DockPanel.Dock="Top" MinHeight="54" Background="#FFFFFF" BorderBrush="#E2E8F0" BorderThickness="0,0,0,1" Padding="24,8">
        <DockPanel VerticalAlignment="Center">
          <StackPanel DockPanel.Dock="Right" Orientation="Horizontal" VerticalAlignment="Center" Margin="12,0,0,0">
            <Border x:Name="HeaderZaloBadge" Background="#ECFDF5" BorderBrush="#6EE7B7" BorderThickness="1" CornerRadius="16" Padding="11,4.5" Margin="0,0,8,0" VerticalAlignment="Center" Cursor="Hand" Visibility="Collapsed">
              <StackPanel Orientation="Horizontal">
                <Border Width="14" Height="14" CornerRadius="7" Background="#10B981" VerticalAlignment="Center" Margin="0,0,6,0">
                  <Path Data="M 3,7.2 L 5.8,9.8 L 11,4.4" Stroke="#FFFFFF" StrokeThickness="1.8" StrokeStartLineCap="Round" StrokeEndLineCap="Round" StrokeLineJoin="Round"/>
                </Border>
                <TextBlock Text="Đã kết nối Zalo" FontSize="11.5" FontWeight="Bold" Foreground="#065F46" VerticalAlignment="Center"/>
              </StackPanel>
            </Border>
            <Button x:Name="HeaderAlreadyInstalledBtn" Style="{StaticResource SoftAccentBtn}" Content="✓ Đã Cài Em Trợ Lý" VerticalAlignment="Center" Padding="13,0" Height="34" FontSize="12.5" Margin="0,0,8,0" ToolTip="Máy đã cài sẵn Em Trợ Lý — bấm để truy cập thẳng vào giao diện Em Trợ Lý đã cài đặt luôn"/>
            <Button x:Name="HeaderUpdateBtn" Style="{StaticResource SecondaryBtn}" Content="↻ Kiểm tra cập nhật" VerticalAlignment="Center" Padding="13,0" Height="34" FontSize="12.5" ToolTip="Kiểm tra phiên bản mới trên GitHub và cập nhật ứng dụng"/>
          </StackPanel>
          <StackPanel VerticalAlignment="Center">
            <TextBlock x:Name="HeaderTitle" Text="Cài đặt nhanh trọn gói A–Z" FontSize="17" FontWeight="Bold" Foreground="#0F172A"/>
            <TextBlock x:Name="HeaderSubtitle" Text="Chọn gói 1 chạm — gọn trọn trên 1 khung hình, tự động cấu hình từ A–Z" FontSize="12" Foreground="#64748B" Margin="0,1,0,0" TextTrimming="CharacterEllipsis"/>
          </StackPanel>
        </DockPanel>
      </Border>

      <!-- Compact GitHub New Version Notification Banner -->
      <Border x:Name="AppUpdateBanner" DockPanel.Dock="Top" Background="#EFF6FF" BorderBrush="#93C5FD" BorderThickness="0,0,0,1" Padding="24,8" Visibility="Collapsed">
        <StackPanel>
          <DockPanel>
            <StackPanel DockPanel.Dock="Right" Orientation="Horizontal" VerticalAlignment="Center" Margin="12,0,0,0">
              <Button x:Name="AppUpdateNotesBtn" Style="{StaticResource SecondaryBtn}" Content="Xem GitHub" Height="29" Padding="11,0" FontSize="11.5" Margin="0,0,6,0"/>
              <Button x:Name="AppUpdateNowBtn" Style="{StaticResource PrimaryBtn}" Content="↑ Cập nhật ngay" Height="29" Padding="13,0" FontSize="11.5" Margin="0,0,6,0"/>
              <Button x:Name="AppUpdateDismissBtn" Style="{StaticResource SecondaryBtn}" Content="Để sau" Height="29" Padding="10,0" FontSize="11.5"/>
            </StackPanel>
            <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
              <Border Background="#2563EB" CornerRadius="5" Padding="6.5,1.5" Margin="0,0,9,0" VerticalAlignment="Center">
                <TextBlock x:Name="AppUpdateBadgeText" Text="BẢN MỚI" FontSize="10" FontWeight="Bold" Foreground="#FFFFFF"/>
              </Border>
              <TextBlock x:Name="AppUpdateTitleText" Text="Đã có phiên bản mới trên GitHub!" FontSize="12.5" FontWeight="SemiBold" Foreground="#1E3A8A" VerticalAlignment="Center" TextWrapping="Wrap"/>
            </StackPanel>
          </DockPanel>
          <ProgressBar x:Name="AppUpdateProgressBar" Style="{StaticResource ModernProgressBar}" Height="6" Minimum="0" Maximum="100" Value="0" Margin="0,6,0,0" Visibility="Collapsed"/>
        </StackPanel>
      </Border>

      <!-- Slim 56px Bottom Sticky Action Bar -->
      <Border DockPanel.Dock="Bottom" MinHeight="56" Background="#FFFFFF" BorderBrush="#E2E8F0" BorderThickness="0,1,0,0" Padding="24,8">
        <DockPanel VerticalAlignment="Center">
          <StackPanel DockPanel.Dock="Right" Orientation="Horizontal" VerticalAlignment="Center" Margin="14,0,0,0">
            <Button x:Name="StopTaskBtn" Style="{StaticResource SoftDangerBtn}" Content="Dừng lại" MinWidth="112" Height="36" Padding="14,0" Margin="0,0,8,0" Visibility="Collapsed"/>
            <Button x:Name="CancelBtn" Style="{StaticResource SecondaryBtn}" Content="Thoát" MinWidth="96" Height="36" Padding="14,0" Margin="0,0,8,0"/>
            <Button x:Name="PrimaryActionBtn" Style="{StaticResource PrimaryBtn}" Content="Cài đặt trọn gói A–Z" MinWidth="184" Height="36" Padding="18,0"/>
          </StackPanel>
          <TextBlock x:Name="FooterHintText" Text="Mẹo: Dán Bot Token rồi bấm Lấy ID tự động để khỏi cần tìm tay." FontSize="12" Foreground="#64748B" VerticalAlignment="Center" TextWrapping="Wrap"/>
        </DockPanel>
      </Border>

      <!-- CENTER CONTENT VIEWS -->
      <Grid Margin="22,14,16,14">

        <!-- VIEW A: LIVE 4-CARD BENTO DASHBOARD (Zero-Scroll Overview) -->
        <ScrollViewer x:Name="ViewDashboard" VerticalScrollBarVisibility="Auto" Padding="0,0,6,0" Visibility="Collapsed">
          <StackPanel>
            <!-- Compact Hero Summary Strip -->
            <Border Background="#EFF6FF" BorderBrush="#BFDBFE" BorderThickness="1" CornerRadius="12" Padding="18,12" Margin="0,0,0,12">
              <DockPanel>
                <StackPanel DockPanel.Dock="Right" Orientation="Horizontal" VerticalAlignment="Center" Margin="12,0,0,0">
                  <Button x:Name="DashBackToSetupBtn" Style="{StaticResource SecondaryBtn}" Content="← Cài đặt mới" Height="34" Padding="12,0" FontSize="12.5" Margin="0,0,8,0" Visibility="Collapsed" ToolTip="Quay về màn hình Cài đặt nhanh trọn gói A–Z nếu bạn muốn cài mới trên máy này"/>
                  <Button x:Name="DashOpenWebBtn" Style="{StaticResource SoftAccentBtn}" Content="Mở Dashboard Web" Height="34" Padding="13,0" FontSize="12.5" Margin="0,0,8,0"/>
                  <Button x:Name="DashRefreshBtn" Style="{StaticResource SecondaryBtn}" Content="Làm mới" Height="34" Padding="13,0" FontSize="12.5"/>
                </StackPanel>
                <StackPanel VerticalAlignment="Center">
                  <TextBlock x:Name="DashHeroTitle" Text="Em Trợ Lý đang sẵn sàng trên máy" FontSize="15" FontWeight="Bold" Foreground="#1E3A8A" TextWrapping="Wrap"/>
                  <TextBlock x:Name="DashHeroSub" Text="Model: gpt-6.2-sol · Owner IDs: —" FontSize="12" Foreground="#3B82F6" Margin="0,2,0,0" TextWrapping="Wrap"/>
                </StackPanel>
              </DockPanel>
            </Border>

            <!-- 2x2 Symmetrical Bento Status Cards -->
            <UniformGrid Columns="2" Margin="0,0,0,12">
              <!-- Card 1: Gateway -->
              <Border Style="{StaticResource CardBorder}" Padding="18,14" Margin="0,0,6,12">
                <DockPanel>
                  <Button x:Name="DashRestartBtn" DockPanel.Dock="Bottom" Style="{StaticResource SecondaryBtn}" Content="Kiểm tra &amp; Khởi động lại" Height="34" FontSize="12.5" HorizontalAlignment="Stretch" Margin="0,12,0,0"/>
                  <StackPanel>
                    <Grid Margin="0,0,0,6">
                      <Grid.ColumnDefinitions><ColumnDefinition Width="*"/><ColumnDefinition Width="Auto"/></Grid.ColumnDefinitions>
                      <StackPanel Grid.Column="0" Orientation="Horizontal" VerticalAlignment="Center" Margin="0,0,8,0">
                        <Ellipse x:Name="CardGwDot" Width="8.5" Height="8.5" Fill="#059669" VerticalAlignment="Center" Margin="0,0,8,0"/>
                        <TextBlock Text="OpenClaw Gateway" FontSize="13.5" FontWeight="Bold"/>
                      </StackPanel>
                      <Border x:Name="CardGwBadge" Grid.Column="1" Background="#ECFDF5" BorderBrush="#A7F3D0" BorderThickness="1" CornerRadius="10" Padding="8.5,2" VerticalAlignment="Center">
                        <TextBlock x:Name="CardGwBadgeText" Text="✓ Đang chạy" FontSize="11" FontWeight="Bold" Foreground="#065F46"/>
                      </Border>
                    </Grid>
                    <TextBlock x:Name="CardGwStatus" Text="Đang kiểm tra..." FontSize="12" Foreground="#475569" TextWrapping="Wrap"/>
                  </StackPanel>
                </DockPanel>
              </Border>

              <!-- Card 2: Telegram -->
              <Border Style="{StaticResource CardBorder}" Padding="18,14" Margin="6,0,0,12">
                <DockPanel>
                  <Button x:Name="DashEditConfigBtn" DockPanel.Dock="Bottom" Style="{StaticResource SoftAccentBtn}" Content="Đổi Owner ID / Bot Token" Height="34" FontSize="12.5" HorizontalAlignment="Stretch" Margin="0,12,0,0"/>
                  <StackPanel>
                    <Grid Margin="0,0,0,6">
                      <Grid.ColumnDefinitions><ColumnDefinition Width="*"/><ColumnDefinition Width="Auto"/></Grid.ColumnDefinitions>
                      <StackPanel Grid.Column="0" Orientation="Horizontal" VerticalAlignment="Center" Margin="0,0,8,0">
                        <Ellipse x:Name="CardTgDot" Width="8.5" Height="8.5" Fill="#059669" VerticalAlignment="Center" Margin="0,0,8,0"/>
                        <TextBlock Text="Kết nối Telegram Bot" FontSize="13.5" FontWeight="Bold"/>
                      </StackPanel>
                      <Border x:Name="CardTgBadge" Grid.Column="1" Background="#ECFDF5" BorderBrush="#A7F3D0" BorderThickness="1" CornerRadius="10" Padding="8.5,2" VerticalAlignment="Center">
                        <TextBlock x:Name="CardTgBadgeText" Text="✓ Đã kết nối" FontSize="11" FontWeight="Bold" Foreground="#065F46"/>
                      </Border>
                    </Grid>
                    <TextBlock x:Name="CardTgStatus" Text="Đang kiểm tra..." FontSize="12" Foreground="#475569" TextWrapping="Wrap"/>
                  </StackPanel>
                </DockPanel>
              </Border>

              <!-- Card 3: Zalo -->
              <Border x:Name="CardZaloBorder" Style="{StaticResource CardBorder}" Padding="18,14" Margin="0,0,6,0">
                <DockPanel>
                  <UniformGrid DockPanel.Dock="Bottom" Columns="2" Margin="0,12,0,0">
                    <Button x:Name="DashZaloQrBtn" Style="{StaticResource SoftAccentBtn}" Content="Quét QR Zalo" Height="34" Padding="8,0" FontSize="12" Margin="0,0,4,0"/>
                    <Button x:Name="DashZaloBtn" Style="{StaticResource SecondaryBtn}" Content="Cài / Đồng bộ lại" Height="34" Padding="8,0" FontSize="12" Margin="4,0,0,0"/>
                  </UniformGrid>
                  <StackPanel>
                    <Grid Margin="0,0,0,6">
                      <Grid.ColumnDefinitions><ColumnDefinition Width="*"/><ColumnDefinition Width="Auto"/></Grid.ColumnDefinitions>
                      <StackPanel Grid.Column="0" Orientation="Horizontal" VerticalAlignment="Center" Margin="0,0,8,0">
                        <Ellipse x:Name="CardZaloDot" Width="8.5" Height="8.5" Fill="#059669" VerticalAlignment="Center" Margin="0,0,8,0"/>
                        <TextBlock Text="Zalo cá nhân (/zaloqr)" FontSize="13.5" FontWeight="Bold"/>
                      </StackPanel>
                      <Border x:Name="CardZaloBadge" Grid.Column="1" Background="#ECFDF5" BorderBrush="#6EE7B7" BorderThickness="1" CornerRadius="10" Padding="8.5,2" VerticalAlignment="Center">
                        <StackPanel Orientation="Horizontal">
                          <Border x:Name="CardZaloBadgeIcon" Width="13" Height="13" CornerRadius="6.5" Background="#10B981" VerticalAlignment="Center" Margin="0,0,5,0">
                            <Path Data="M 2.8,6.8 L 5.4,9.2 L 10.2,4" Stroke="#FFFFFF" StrokeThickness="1.8" StrokeStartLineCap="Round" StrokeEndLineCap="Round" StrokeLineJoin="Round"/>
                          </Border>
                          <TextBlock x:Name="CardZaloBadgeText" Text="Đã kết nối" FontSize="11" FontWeight="Bold" Foreground="#065F46" VerticalAlignment="Center"/>
                        </StackPanel>
                      </Border>
                    </Grid>
                    <TextBlock x:Name="CardZaloStatus" Text="Đang kiểm tra..." FontSize="12" Foreground="#475569" TextWrapping="Wrap"/>
                  </StackPanel>
                </DockPanel>
              </Border>

              <!-- Card 4: Antigravity & Codex -->
              <Border Style="{StaticResource CardBorder}" Padding="18,14" Margin="6,0,0,0">
                <DockPanel>
                  <UniformGrid DockPanel.Dock="Bottom" Columns="2" Margin="0,12,0,0">
                    <Button x:Name="DashCodexRepairBtn" Style="{StaticResource SecondaryBtn}" Content="Cài / Sửa Antigravity" Height="34" Padding="8,0" FontSize="12" Margin="0,0,4,0"/>
                    <Button x:Name="DashOpenCodexBtn" Style="{StaticResource SoftAccentBtn}" Content="Dùng Codex CLI" Height="34" Padding="8,0" FontSize="12" Margin="4,0,0,0"/>
                  </UniformGrid>
                  <StackPanel>
                    <Grid Margin="0,0,0,6">
                      <Grid.ColumnDefinitions><ColumnDefinition Width="*"/><ColumnDefinition Width="Auto"/></Grid.ColumnDefinitions>
                      <StackPanel Grid.Column="0" Orientation="Horizontal" VerticalAlignment="Center" Margin="0,0,8,0">
                        <Ellipse x:Name="CardCodexDot" Width="8.5" Height="8.5" Fill="#059669" VerticalAlignment="Center" Margin="0,0,8,0"/>
                        <TextBlock Text="Antigravity &amp; Codex CLI" FontSize="13.5" FontWeight="Bold"/>
                      </StackPanel>
                      <Border x:Name="CardCodexBadge" Grid.Column="1" Background="#ECFDF5" BorderBrush="#A7F3D0" BorderThickness="1" CornerRadius="10" Padding="8.5,2" VerticalAlignment="Center">
                        <TextBlock x:Name="CardCodexBadgeText" Text="✓ Sẵn sàng" FontSize="11" FontWeight="Bold" Foreground="#065F46"/>
                      </Border>
                    </Grid>
                    <TextBlock x:Name="CardCodexStatus" Text="Đang kiểm tra..." FontSize="12" Foreground="#475569" TextWrapping="Wrap"/>
                  </StackPanel>
                </DockPanel>
              </Border>
            </UniformGrid>

            <!-- Single Clean Quick-Maintenance Strip (Redundant Reset Card Moved to Hệ thống & Hỗ trợ) -->
            <Border Style="{StaticResource CardBorder}" Padding="18,13">
              <DockPanel>
                <StackPanel DockPanel.Dock="Right" Orientation="Horizontal" VerticalAlignment="Center">
                  <Button x:Name="DashAutoHealBtn" Style="{StaticResource PrimaryBtn}" Content="✨ Tự sửa lỗi bằng Codex" Height="35" Padding="15,0" FontSize="12.5" Margin="0,0,8,0"/>
                  <Button x:Name="DashExportBtn" Style="{StaticResource SecondaryBtn}" Content="Xuất báo cáo hỗ trợ" Height="35" Padding="13,0" FontSize="12.5"/>
                </StackPanel>
                <StackPanel VerticalAlignment="Center" Margin="0,0,14,0">
                  <TextBlock Text="Chẩn đoán &amp; Tự động sửa lỗi thông minh" FontSize="14" FontWeight="Bold"/>
                  <TextBlock Text="Trợ lý gặp trục trặc? Để Codex CLI đọc nhật ký và khắc phục tự động, giữ nguyên 100% dữ liệu cũ." FontSize="12" Foreground="#64748B" Margin="0,2,0,0" TextWrapping="Wrap"/>
                </StackPanel>
              </DockPanel>
            </Border>
          </StackPanel>
        </ScrollViewer>

        <!-- VIEW B: COMPACT ZERO-SCROLL SETUP & QUICK-EDIT FORM -->
        <ScrollViewer x:Name="ViewSetupForm" VerticalScrollBarVisibility="Auto" Padding="0,0,6,0" Visibility="Visible">
          <StackPanel>
            <!-- Mode Notice Banner (Visible in Manage Mode) -->
            <Border x:Name="ManageEditBanner" Background="#ECFDF5" BorderBrush="#A7F3D0" BorderThickness="1" CornerRadius="10" Padding="15,9" Margin="0,0,0,12" Visibility="Collapsed">
              <TextBlock Text="✓ Chế độ Chỉnh sửa nhanh: Chỉ cần sửa ô bạn muốn đổi rồi bấm Lưu thay đổi (~3 giây). Bot Token &amp; API Key có thể để trống để giữ nguyên mã cũ." FontSize="12" FontWeight="SemiBold" Foreground="#065F46" TextWrapping="Wrap"/>
            </Border>

            <!-- Saved Draft Notice Banner -->
            <Border x:Name="SavedDraftBanner" Background="#EFF6FF" BorderBrush="#BFDBFE" BorderThickness="1" CornerRadius="10" Padding="15,8" Margin="0,0,0,12" Visibility="Collapsed">
              <DockPanel>
                <Button x:Name="ClearSavedDraftBtn" DockPanel.Dock="Right" Style="{StaticResource SecondaryBtn}" Content="Xóa thông số đã lưu" Height="28" Padding="11,0" FontSize="11.5" Margin="12,0,0,0" VerticalAlignment="Center"/>
                <TextBlock x:Name="SavedDraftBannerText" Text="✓ Đã tự động điền lại các thông số bạn đã nhập ở lần trước (lưu mã hóa an toàn trên máy)." FontSize="12" FontWeight="SemiBold" Foreground="#1E40AF" TextWrapping="Wrap" VerticalAlignment="Center"/>
              </DockPanel>
            </Border>

            <!-- Step 1: Compact 1-Click Combo Selector -->
            <Border x:Name="SetupComboCard" Style="{StaticResource CardBorder}" Padding="18,13" Margin="0,0,0,12">
              <StackPanel>
                <DockPanel Margin="0,0,0,10">
                  <TextBlock x:Name="SetupLicenseAutoNote" DockPanel.Dock="Right" Text="✓ Tự động dùng khóa codex.anhlaptrinh.vn đã kích hoạt" FontSize="11.5" FontWeight="SemiBold" Foreground="#059669" VerticalAlignment="Center"/>
                  <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
                    <Border Width="22" Height="22" CornerRadius="6" Background="#EFF6FF" Margin="0,0,8,0">
                      <TextBlock Text="1" FontSize="12" FontWeight="Bold" Foreground="#2563EB" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                    </Border>
                    <TextBlock Text="Chọn gói cài đặt 1 chạm" FontSize="14.5" FontWeight="Bold" VerticalAlignment="Center"/>
                  </StackPanel>
                </DockPanel>
                <UniformGrid Columns="3">
                  <Border x:Name="ComboFullOption" Background="#EFF6FF" BorderBrush="#2563EB" BorderThickness="1.5" CornerRadius="10" Padding="12,10" Margin="0,0,5,0" Cursor="Hand">
                    <StackPanel>
                      <WrapPanel Orientation="Horizontal">
                        <TextBlock x:Name="ComboFullDot" Text="● " FontSize="13" FontWeight="Bold" Foreground="#2563EB"/>
                        <TextBlock Text="Trọn gói Em Trợ Lý (4 món)" FontSize="12.5" FontWeight="Bold" Foreground="#1E40AF"/>
                        <Border Background="#DBEAFE" CornerRadius="5" Padding="5.5,1" Margin="6,1,0,0" VerticalAlignment="Center">
                          <TextBlock Text="KHUYÊN DÙNG" FontSize="8.5" FontWeight="Bold" Foreground="#1D4ED8"/>
                        </Border>
                      </WrapPanel>
                      <TextBlock Text="Codex CLI · Antigravity IDE · Extension · OpenClaw &amp; Zalo" FontSize="11" Foreground="#3B82F6" Margin="0,3,0,0" TextWrapping="Wrap"/>
                    </StackPanel>
                  </Border>
                  <Border x:Name="ComboDevOption" Background="#FFFFFF" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="10" Padding="12,10" Margin="5,0,5,0" Cursor="Hand">
                    <StackPanel>
                      <WrapPanel Orientation="Horizontal">
                        <TextBlock x:Name="ComboDevDot" Text="○ " FontSize="13" FontWeight="Bold" Foreground="#64748B"/>
                        <TextBlock Text="Chỉ bộ Lập trình AI (3 món)" FontSize="12.5" FontWeight="Bold" Foreground="#0F172A"/>
                      </WrapPanel>
                      <TextBlock Text="Codex CLI · Antigravity IDE · Extension (Không cần Telegram)" FontSize="11" Foreground="#64748B" Margin="0,3,0,0" TextWrapping="Wrap"/>
                    </StackPanel>
                  </Border>
                  <Border x:Name="ComboInstalledOption" Background="#F0FDF4" BorderBrush="#34D399" BorderThickness="1.5" CornerRadius="10" Padding="12,10" Margin="5,0,0,0" Cursor="Hand" ToolTip="Dành cho máy đã cài sẵn Em Trợ Lý — bấm để truy cập thẳng vào giao diện Em Trợ Lý đã cài đặt luôn">
                    <StackPanel>
                      <WrapPanel Orientation="Horizontal">
                        <TextBlock x:Name="ComboInstalledDot" Text="○ " FontSize="13" FontWeight="Bold" Foreground="#059669"/>
                        <TextBlock Text="Đã Cài Em Trợ Lý" FontSize="12.5" FontWeight="Bold" Foreground="#065F46"/>
                        <Border Background="#DCFCE7" CornerRadius="5" Padding="5.5,1" Margin="6,1,0,0" VerticalAlignment="Center">
                          <TextBlock Text="VÀO THẲNG →" FontSize="8.5" FontWeight="Bold" Foreground="#15803D"/>
                        </Border>
                      </WrapPanel>
                      <TextBlock Text="Máy đã cài sẵn trợ lý · Bấm chọn để vào thẳng giao diện Em Trợ Lý luôn" FontSize="11" Foreground="#047857" Margin="0,3,0,0" TextWrapping="Wrap"/>
                    </StackPanel>
                  </Border>
                </UniformGrid>
                <Border x:Name="ComboDevReadyBanner" Background="#F0FDF4" BorderBrush="#BBF7D0" BorderThickness="1" CornerRadius="8" Padding="14,10" Margin="0,10,0,0" Visibility="Collapsed">
                  <TextBlock Text="✓ Dùng thẳng khóa bản quyền codex.anhlaptrinh.vn đã kích hoạt — không cần cấu hình Telegram. Bấm &quot;Cài ngay 3 món (1 chạm)&quot; ở góc dưới phải để bắt đầu ngay!" FontSize="12" FontWeight="SemiBold" Foreground="#166534" TextWrapping="Wrap"/>
                </Border>
              </StackPanel>
            </Border>

            <!-- Step 2: Streamlined Connection + 2-Column Options + SINGLE Unified Advanced Drawer -->
            <Border x:Name="SetupTelegramCard" Style="{StaticResource CardBorder}" Padding="18,14">
              <StackPanel>
                <DockPanel Margin="0,0,0,10">
                  <CheckBox x:Name="ShowSecretCheck" DockPanel.Dock="Right" Content="Hiện mã" VerticalAlignment="Center" FontSize="12" Foreground="#475569"/>
                  <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
                    <Border Width="22" Height="22" CornerRadius="6" Background="#EFF6FF" Margin="0,0,8,0">
                      <TextBlock Text="2" FontSize="12" FontWeight="Bold" Foreground="#2563EB" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                    </Border>
                    <TextBlock Text="Kết nối Telegram Bot &amp; Quyền hoạt động (Telegram tùy chọn — có thể bỏ trống)" FontSize="14.5" FontWeight="Bold" VerticalAlignment="Center"/>
                  </StackPanel>
                </DockPanel>

                <!-- Primary Input: Bot Token + Auto-fetch IDs + Test Connection -->
                <DockPanel Margin="0,0,0,5">
                  <Button x:Name="OpenTelegramWebBtn" DockPanel.Dock="Right" Background="Transparent" BorderThickness="0" Padding="6,0" Cursor="Hand" VerticalAlignment="Center" Content="Mở Telegram Web (@BotFather) ↗" FontSize="11.5" FontWeight="SemiBold" Foreground="#2563EB" ToolTip="Mở Telegram Web trên trình duyệt — dùng thay thế ngay nếu Telegram Desktop trên máy chưa cài hoặc báo lỗi update"/>
                  <TextBlock x:Name="TokenFieldLabel" Style="{StaticResource FieldLabel}" Text="Telegram Bot Token (tùy chọn — để trống nếu chưa dùng Telegram, hoặc dán mã @BotFather rồi bấm Lấy ID)" Margin="0" VerticalAlignment="Center" TextTrimming="CharacterEllipsis"/>
                </DockPanel>
                <Grid Margin="0,0,0,5">
                  <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="*"/>
                    <ColumnDefinition Width="8"/>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="8"/>
                    <ColumnDefinition Width="Auto"/>
                  </Grid.ColumnDefinitions>
                  <Grid Grid.Column="0">
                    <PasswordBox x:Name="TokenPwdBox" Style="{StaticResource ModernPassword}"/>
                    <TextBox x:Name="TokenPlainBox" Style="{StaticResource ModernInput}" Visibility="Collapsed"/>
                  </Grid>
                  <Button x:Name="AutoFetchIdBtn" Grid.Column="2" Style="{StaticResource SoftAccentBtn}" Content="Lấy ID tự động" Height="36" Padding="14,0"/>
                  <Button x:Name="TestConnBtn" Grid.Column="4" Style="{StaticResource SecondaryBtn}" Content="Kiểm tra kết nối" Height="36" Padding="13,0"/>
                </Grid>
                <TextBlock Text="Mẹo: Nếu Telegram Desktop trên máy báo lỗi update (&quot;Failed to update Telegram / Error code: 3&quot;), bấm Cancel rồi lấy token bằng nút Mở Telegram Web hoặc điện thoại." FontSize="11" Foreground="#64748B" Margin="0,0,0,9" TextWrapping="Wrap"/>

                <!-- Live Verification Feedback Pill -->
                <Border x:Name="LiveCheckBanner" Background="#F8FAFC" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="8" Padding="12,8" Margin="0,0,0,10" Visibility="Collapsed">
                  <TextBlock x:Name="LiveCheckText" Text="" FontSize="12" Foreground="#334155" TextWrapping="Wrap"/>
                </Border>

                <!-- Compact 2-Column Side-by-Side Options (Zalo + Full Exec Consent) -->
                <UniformGrid x:Name="SetupQuickChecksGrid" Columns="2" Margin="0,0,0,10">
                  <Border x:Name="SetupZaloBox" Background="#F8FAFC" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="9" Padding="12,9" Margin="0,0,6,0">
                    <StackPanel>
                      <CheckBox x:Name="ZaloCheck" Content="Kèm Zalo cá nhân (/zaloqr)" FontSize="12.5" FontWeight="Bold" Foreground="#0F172A"/>
                      <TextBlock Text="Tự cài plugin quét mã QR Zalo gửi qua Telegram" FontSize="11.5" Foreground="#64748B" Margin="22,2,0,0" TextWrapping="Wrap"/>
                    </StackPanel>
                  </Border>
                  <Border x:Name="InstallOptionsCard" Background="#FFFBEB" BorderBrush="#FDE68A" BorderThickness="1" CornerRadius="9" Padding="12,9" Margin="6,0,0,0">
                    <StackPanel>
                      <CheckBox x:Name="FullAccessCheck" Content="Đồng ý cấp quyền Full Exec" FontSize="12.5" FontWeight="Bold" Foreground="#92400E"/>
                      <TextBlock Text="Cho phép Owner (và nhóm nếu có) đọc/sửa tệp, chạy lệnh" FontSize="11.5" Foreground="#B45309" Margin="22,2,0,0" TextWrapping="Wrap"/>
                    </StackPanel>
                  </Border>
                </UniformGrid>

                <!-- SINGLE Unified Collapsible Advanced Drawer (Merged from 2 Separate Expanders!) -->
                <Border Background="#F8FAFC" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="9" Padding="12,7">
                  <Expander x:Name="SetupExtraExpander" Header="Tùy chỉnh nâng cao (Owner/Group thủ công, Model AI, Tên trợ lý, Cổng Gateway &amp; Phong cách)" FontSize="12.5" FontWeight="SemiBold" Foreground="#475569" IsExpanded="False">
                    <StackPanel Margin="0,10,0,2">
                      <Grid Margin="0,0,0,10">
                        <Grid.ColumnDefinitions>
                          <ColumnDefinition Width="*"/>
                          <ColumnDefinition Width="12"/>
                          <ColumnDefinition Width="*"/>
                        </Grid.ColumnDefinitions>
                        <StackPanel Grid.Column="0">
                          <TextBlock Style="{StaticResource FieldLabel}" Text="Telegram Owner IDs (số dương, cách bởi dấu phẩy)" Margin="0,0,0,4"/>
                          <TextBox x:Name="OwnersBox" Style="{StaticResource ModernInput}" Height="34"/>
                        </StackPanel>
                        <StackPanel Grid.Column="2">
                          <TextBlock Style="{StaticResource FieldLabel}" Text="Telegram Group IDs (tùy chọn, cách bởi dấu phẩy — không cần tag/mention)" Margin="0,0,0,4"/>
                          <TextBox x:Name="GroupBox" Style="{StaticResource ModernInput}" Height="34" ToolTip="Có thể nhập nhiều ID nhóm âm, cách nhau bằng dấu phẩy (vd: -100111,-100222). Tất cả nhóm khai báo đều tự trả lời không cần @mention/tag bot. Bỏ trống nếu chỉ dùng DM."/>
                        </StackPanel>
                      </Grid>

                      <Grid Margin="0,0,0,10">
                        <Grid.ColumnDefinitions>
                          <ColumnDefinition Width="1.2*"/>
                          <ColumnDefinition Width="10"/>
                          <ColumnDefinition Width="1.2*"/>
                          <ColumnDefinition Width="10"/>
                          <ColumnDefinition Width="0.8*"/>
                          <ColumnDefinition Width="10"/>
                          <ColumnDefinition Width="0.95*"/>
                          <ColumnDefinition Width="10"/>
                          <ColumnDefinition Width="0.95*"/>
                        </Grid.ColumnDefinitions>
                        <StackPanel Grid.Column="0">
                          <TextBlock Style="{StaticResource FieldLabel}" Text="Mô hình AI (Model)" Margin="0,0,0,4"/>
                          <ComboBox x:Name="ModelBox" Style="{StaticResource ModernComboBox}" Height="34"/>
                        </StackPanel>
                        <StackPanel Grid.Column="2">
                          <TextBlock Style="{StaticResource FieldLabel}" Text="Tên trợ lý hiển thị" Margin="0,0,0,4"/>
                          <TextBox x:Name="AssistantBox" Style="{StaticResource ModernInput}" Height="34" Text="Em Trợ Lý"/>
                        </StackPanel>
                        <StackPanel Grid.Column="4">
                          <TextBlock Style="{StaticResource FieldLabel}" Text="Cổng Gateway" Margin="0,0,0,4"/>
                          <TextBox x:Name="PortBox" Style="{StaticResource ModernInput}" Height="34" Text="0"/>
                        </StackPanel>
                        <StackPanel Grid.Column="6">
                          <TextBlock Style="{StaticResource FieldLabel}" Text="Gateway Token" Margin="0,0,0,4"/>
                          <TextBox x:Name="GatewayTokenBox" Style="{StaticResource ModernInput}" Height="34" Text="emtroly" IsEnabled="False" Background="#F1F5F9" Foreground="#334155" ToolTip="OpenClaw Gateway Token mặc định cố định luôn là emtroly"/>
                        </StackPanel>
                        <StackPanel Grid.Column="8">
                          <TextBlock Style="{StaticResource FieldLabel}" Text="Owner nhận QR Zalo" Margin="0,0,0,4"/>
                          <TextBox x:Name="QrOwnerBox" Style="{StaticResource ModernInput}" Height="34"/>
                        </StackPanel>
                      </Grid>

                      <Grid Margin="0,0,0,10">
                        <Grid.ColumnDefinitions>
                          <ColumnDefinition Width="*"/>
                          <ColumnDefinition Width="12"/>
                          <ColumnDefinition Width="*"/>
                          <ColumnDefinition Width="12"/>
                          <ColumnDefinition Width="*"/>
                        </Grid.ColumnDefinitions>
                        <StackPanel Grid.Column="0">
                          <TextBlock Style="{StaticResource FieldLabel}" Text="Đối tượng phục vụ (tùy chọn)" Margin="0,0,0,4"/>
                          <TextBox x:Name="AudienceBox" Style="{StaticResource ModernInput}" Height="34"/>
                        </StackPanel>
                        <StackPanel Grid.Column="2">
                          <TextBlock Style="{StaticResource FieldLabel}" Text="Cách xưng hô (tùy chọn)" Margin="0,0,0,4"/>
                          <TextBox x:Name="AddressingBox" Style="{StaticResource ModernInput}" Height="34"/>
                        </StackPanel>
                        <StackPanel Grid.Column="4">
                          <TextBlock Style="{StaticResource FieldLabel}" Text="Phong cách trả lời (tùy chọn)" Margin="0,0,0,4"/>
                          <TextBox x:Name="StyleBox" Style="{StaticResource ModernInput}" Height="34"/>
                        </StackPanel>
                      </Grid>

                      <Grid>
                        <Grid.ColumnDefinitions>
                          <ColumnDefinition Width="1.4*"/>
                          <ColumnDefinition Width="12"/>
                          <ColumnDefinition Width="*"/>
                        </Grid.ColumnDefinitions>
                        <StackPanel Grid.Column="0">
                          <TextBlock x:Name="ApiKeyFieldLabel" Style="{StaticResource FieldLabel}" Text="Provider API Key (dùng chung Em Trợ Lý &amp; Codex CLI)" Margin="0,0,0,4"/>
                          <Grid>
                            <PasswordBox x:Name="ApiKeyPwdBox" Style="{StaticResource ModernPassword}" Height="34"/>
                            <TextBox x:Name="ApiKeyPlainBox" Style="{StaticResource ModernInput}" Height="34" Visibility="Collapsed"/>
                          </Grid>
                        </StackPanel>
                        <StackPanel Grid.Column="2">
                          <TextBlock Style="{StaticResource FieldLabel}" Text="Máy chủ AI chính thức (HTTPS)" Margin="0,0,0,4"/>
                          <TextBox x:Name="BaseUrlBox" Style="{StaticResource ModernInput}" Height="34" Text="https://codex.anhlaptrinh.vn/v1"/>
                        </StackPanel>
                      </Grid>

                      <CheckBox x:Name="ExistingEditorCheck" Content="Bỏ qua cài đặt Antigravity IDE (vẫn luôn cài đặt Codex CLI để tự sửa lỗi cài đặt)" FontSize="12" Foreground="#64748B" Margin="0,10,0,0"/>
                    </StackPanel>
                  </Expander>
                </Border>
              </StackPanel>
            </Border>
          </StackPanel>
        </ScrollViewer>

        <!-- VIEW C: LIVE 5-STEP PROGRESS CHECKLIST & AUTO-HEAL -->
        <ScrollViewer x:Name="ViewProgress" VerticalScrollBarVisibility="Auto" Padding="0,0,6,0" Visibility="Collapsed">
          <StackPanel>
            <!-- Status Banner + Rounded Progress Bar -->
            <Border x:Name="ProgressCard" Background="#EFF6FF" BorderBrush="#BFDBFE" BorderThickness="1" CornerRadius="12" Padding="20,16" Margin="0,0,0,14">
              <StackPanel>
                <TextBlock x:Name="CoreReadyText" Text="" FontSize="13" FontWeight="SemiBold" Foreground="#059669" Margin="0,0,0,4" Visibility="Collapsed"/>
                <DockPanel Margin="0,0,0,10">
                  <TextBlock x:Name="ProgressPercentText" DockPanel.Dock="Right" Text="0%" FontSize="15.5" FontWeight="Bold" Foreground="#2563EB" VerticalAlignment="Center"/>
                  <TextBlock x:Name="StatusText" Text="Mọi thứ đã sẵn sàng. Bấm Cài đặt trọn gói A–Z để bắt đầu." FontSize="14.5" FontWeight="Bold" Foreground="#0F172A" TextWrapping="Wrap" Margin="0,0,12,0"/>
                </DockPanel>
                <ProgressBar x:Name="InstallProgressBar" Style="{StaticResource ModernProgressBar}" Minimum="0" Maximum="100" Value="0"/>
              </StackPanel>
            </Border>

            <!-- 5-Step Checklist Card (Auto-Width Pill Badges — Never Clips Long Statuses) -->
            <Border x:Name="InstallChecklistCard" Style="{StaticResource CardBorder}" Margin="0,0,0,14">
              <StackPanel>
                <TextBlock Text="Tiến trình tự động từ A–Z" FontSize="15" FontWeight="Bold" Margin="0,0,0,12"/>

                <Border BorderBrush="#F1F5F9" BorderThickness="0,0,0,1" Padding="0,0,0,10" Margin="0,0,0,10">
                  <Grid>
                    <Grid.ColumnDefinitions><ColumnDefinition Width="30"/><ColumnDefinition Width="*"/><ColumnDefinition Width="Auto"/></Grid.ColumnDefinitions>
                    <TextBlock x:Name="Step1Icon" Grid.Column="0" Text="○" FontSize="15" FontWeight="Bold" Foreground="#94A3B8" VerticalAlignment="Center"/>
                    <TextBlock x:Name="Step1Text" Grid.Column="1" Text="Bước 1 · Kiểm tra kết nối API &amp; Bot Telegram" FontSize="13.5" Foreground="#334155" VerticalAlignment="Center" TextWrapping="Wrap"/>
                    <Border Grid.Column="2" MinWidth="112" Background="#F8FAFC" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="10" Padding="10,3" Margin="12,0,0,0" HorizontalAlignment="Right" VerticalAlignment="Center">
                      <TextBlock x:Name="Step1Badge" Text="Chờ thực hiện" FontSize="11.5" FontWeight="SemiBold" Foreground="#64748B" HorizontalAlignment="Center"/>
                    </Border>
                  </Grid>
                </Border>

                <Border BorderBrush="#F1F5F9" BorderThickness="0,0,0,1" Padding="0,0,0,10" Margin="0,0,0,10">
                  <Grid>
                    <Grid.ColumnDefinitions><ColumnDefinition Width="30"/><ColumnDefinition Width="*"/><ColumnDefinition Width="Auto"/></Grid.ColumnDefinitions>
                    <TextBlock x:Name="Step2Icon" Grid.Column="0" Text="○" FontSize="15" FontWeight="Bold" Foreground="#94A3B8" VerticalAlignment="Center"/>
                    <TextBlock x:Name="Step2Text" Grid.Column="1" Text="Bước 2 · Ưu tiên cài Codex CLI → Antigravity IDE → Codex Extension" FontSize="13.5" Foreground="#334155" VerticalAlignment="Center" TextWrapping="Wrap"/>
                    <Border Grid.Column="2" MinWidth="112" Background="#F8FAFC" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="10" Padding="10,3" Margin="12,0,0,0" HorizontalAlignment="Right" VerticalAlignment="Center">
                      <TextBlock x:Name="Step2Badge" Text="Chờ thực hiện" FontSize="11.5" FontWeight="SemiBold" Foreground="#64748B" HorizontalAlignment="Center"/>
                    </Border>
                  </Grid>
                </Border>

                <Border BorderBrush="#F1F5F9" BorderThickness="0,0,0,1" Padding="0,0,0,10" Margin="0,0,0,10">
                  <Grid>
                    <Grid.ColumnDefinitions><ColumnDefinition Width="30"/><ColumnDefinition Width="*"/><ColumnDefinition Width="Auto"/></Grid.ColumnDefinitions>
                    <TextBlock x:Name="Step3Icon" Grid.Column="0" Text="○" FontSize="15" FontWeight="Bold" Foreground="#94A3B8" VerticalAlignment="Center"/>
                    <TextBlock x:Name="Step3Text" Grid.Column="1" Text="Bước 3 · Chuẩn bị môi trường (Node.js, Python, FFmpeg)" FontSize="13.5" Foreground="#334155" VerticalAlignment="Center" TextWrapping="Wrap"/>
                    <Border Grid.Column="2" MinWidth="112" Background="#F8FAFC" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="10" Padding="10,3" Margin="12,0,0,0" HorizontalAlignment="Right" VerticalAlignment="Center">
                      <TextBlock x:Name="Step3Badge" Text="Chờ thực hiện" FontSize="11.5" FontWeight="SemiBold" Foreground="#64748B" HorizontalAlignment="Center"/>
                    </Border>
                  </Grid>
                </Border>

                <Border BorderBrush="#F1F5F9" BorderThickness="0,0,0,1" Padding="0,0,0,10" Margin="0,0,0,10">
                  <Grid>
                    <Grid.ColumnDefinitions><ColumnDefinition Width="30"/><ColumnDefinition Width="*"/><ColumnDefinition Width="Auto"/></Grid.ColumnDefinitions>
                    <TextBlock x:Name="Step4Icon" Grid.Column="0" Text="○" FontSize="15" FontWeight="Bold" Foreground="#94A3B8" VerticalAlignment="Center"/>
                    <TextBlock x:Name="Step4Text" Grid.Column="1" Text="Bước 4 · Cài OpenClaw, tạo ảnh, kỹ năng văn phòng &amp; Gateway" FontSize="13.5" Foreground="#334155" VerticalAlignment="Center" TextWrapping="Wrap"/>
                    <Border Grid.Column="2" MinWidth="112" Background="#F8FAFC" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="10" Padding="10,3" Margin="12,0,0,0" HorizontalAlignment="Right" VerticalAlignment="Center">
                      <TextBlock x:Name="Step4Badge" Text="Chờ thực hiện" FontSize="11.5" FontWeight="SemiBold" Foreground="#64748B" HorizontalAlignment="Center"/>
                    </Border>
                  </Grid>
                </Border>

                <Grid>
                  <Grid.ColumnDefinitions><ColumnDefinition Width="30"/><ColumnDefinition Width="*"/><ColumnDefinition Width="Auto"/></Grid.ColumnDefinitions>
                  <TextBlock x:Name="Step5Icon" Grid.Column="0" Text="○" FontSize="15" FontWeight="Bold" Foreground="#94A3B8" VerticalAlignment="Center"/>
                  <TextBlock x:Name="Step5Text" Grid.Column="1" Text="Bước 5 · Cài đặt Zalo cá nhân &amp; lệnh /zaloqr, /zalostatus" FontSize="13.5" Foreground="#334155" VerticalAlignment="Center" TextWrapping="Wrap"/>
                  <Border Grid.Column="2" MinWidth="112" Background="#F8FAFC" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="10" Padding="10,3" Margin="12,0,0,0" HorizontalAlignment="Right" VerticalAlignment="Center">
                    <TextBlock x:Name="Step5Badge" Text="Chờ thực hiện" FontSize="11.5" FontWeight="SemiBold" Foreground="#64748B" HorizontalAlignment="Center"/>
                  </Border>
                </Grid>
              </StackPanel>
            </Border>

            <!-- Auto-Heal Note -->
            <Border x:Name="AutoHealNoteBorder" Background="#FFFFFF" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="12" Padding="18,13" Margin="0,0,0,12">
              <TextBlock x:Name="AutoHealProgressNote" Text="Tự động sửa lỗi (Auto-Heal): Bộ cài luôn cài đặt Codex CLI trước tiên — nếu gặp sự cố ở bất kỳ bước nào tiếp theo, Codex CLI sẽ tự chẩn đoán và khắc phục ngay." FontSize="12.5" Foreground="#475569" TextWrapping="Wrap"/>
            </Border>

            <!-- Retry Codex Key Panel -->
            <Border x:Name="RetryEditorPanel" Style="{StaticResource CardBorder}" Margin="0,0,0,12" Visibility="Collapsed">
              <StackPanel>
                <TextBlock Style="{StaticResource FieldLabel}" Text="Nhập Khóa API để tiếp tục cài Antigravity &amp; Codex CLI:"/>
                <PasswordBox x:Name="RetryKeyPwdBox" Style="{StaticResource ModernPassword}"/>
              </StackPanel>
            </Border>

            <!-- Rich In-Place Error & Diagnostic Card -->
            <Border x:Name="InstallFailureActions" Background="#FFFFFF" BorderBrush="#FCA5A5" BorderThickness="1.5" CornerRadius="12" Padding="20,16" Margin="0,0,0,12" Visibility="Collapsed">
              <StackPanel>
                <DockPanel Margin="0,0,0,10">
                  <StackPanel DockPanel.Dock="Right" Orientation="Horizontal" VerticalAlignment="Center">
                    <Button x:Name="BtnCopyErrorDetail" Style="{StaticResource SecondaryBtn}" Content="Sao chép lỗi" Height="32" Padding="12,0" FontSize="12" Margin="0,0,8,0"/>
                    <Button x:Name="BtnOpenCodexFromError" Style="{StaticResource SoftAccentBtn}" Content="Mở Công cụ Codex CLI →" Height="32" Padding="12,0" FontSize="12"/>
                  </StackPanel>
                  <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
                    <Border Background="#FEF2F2" BorderBrush="#FECACA" BorderThickness="1" CornerRadius="12" Padding="10,3" Margin="0,0,8,0">
                      <StackPanel Orientation="Horizontal">
                        <Ellipse Width="7" Height="7" Fill="#DC2626" VerticalAlignment="Center" Margin="0,0,6,0"/>
                        <TextBlock Text="CHI TIẾT SỰ CỐ &amp; CHẨN ĐOÁN" FontSize="11" FontWeight="Bold" Foreground="#B91C1C" VerticalAlignment="Center"/>
                      </StackPanel>
                    </Border>
                    <Border x:Name="ErrorStepPill" Background="#FFFBEB" BorderBrush="#FDE68A" BorderThickness="1" CornerRadius="10" Padding="8,2" VerticalAlignment="Center">
                      <TextBlock x:Name="ErrorStepText" Text="Cần kiểm tra" FontSize="11.5" FontWeight="SemiBold" Foreground="#B45309"/>
                    </Border>
                  </StackPanel>
                </DockPanel>
                <TextBlock x:Name="ErrorSummaryHeading" Text="Nguyên nhân ghi nhận trên máy:" FontSize="13.5" FontWeight="Bold" Foreground="#991B1B" TextWrapping="Wrap" Margin="0,0,0,8"/>
                <Border Background="#FFF8F8" BorderBrush="#FECACA" BorderThickness="1" CornerRadius="8" Padding="2" Margin="0,0,0,12">
                  <TextBox x:Name="ErrorDetailBox" FontFamily="Segoe UI" FontSize="12.5" Foreground="#1E293B" Background="Transparent" BorderThickness="0" TextWrapping="Wrap" MaxHeight="126" Padding="10,7"/>
                </Border>
                <UniformGrid Columns="3">
                  <Button x:Name="BtnInstallAutoHeal" Style="{StaticResource PrimaryBtn}" Content="Tự sửa lỗi bằng Codex" Padding="8,0" Margin="0,0,6,0"/>
                  <Button x:Name="BtnBackToSetup" Style="{StaticResource SecondaryBtn}" Content="Quay lại kiểm tra cấu hình" Padding="8,0" Margin="3,0,3,0"/>
                  <Button x:Name="BtnProgressExport" Style="{StaticResource SecondaryBtn}" Content="Xuất báo cáo hỗ trợ (.txt)" Padding="8,0" Margin="6,0,0,0"/>
                </UniformGrid>
              </StackPanel>
            </Border>
          </StackPanel>
        </ScrollViewer>

        <!-- VIEW D: CODEX CLI WORKSPACE (Compact Command Header + Spacious Output) -->
        <Grid x:Name="ViewCodex" Margin="0,0,6,0" Visibility="Collapsed">
          <Grid.RowDefinitions>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="*"/>
          </Grid.RowDefinitions>

          <!-- Unified Compact Command & Workspace Card -->
          <Border Grid.Row="0" Style="{StaticResource CardBorder}" Margin="0,0,0,12" Padding="16,13">
            <StackPanel>
              <Grid Margin="0,0,0,10">
                <Grid.ColumnDefinitions>
                  <ColumnDefinition Width="Auto"/>
                  <ColumnDefinition Width="*"/>
                  <ColumnDefinition Width="Auto"/>
                  <ColumnDefinition Width="Auto"/>
                  <ColumnDefinition Width="Auto"/>
                  <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>
                <TextBlock Grid.Column="0" Text="Thư mục:" FontSize="12.5" FontWeight="Bold" Foreground="#334155" VerticalAlignment="Center" Margin="0,0,8,0"/>
                <TextBox x:Name="CodexDirBox" Grid.Column="1" Style="{StaticResource ModernInput}" Height="34"/>
                <Button x:Name="CodexBrowseBtn" Grid.Column="2" Style="{StaticResource SecondaryBtn}" Content="Chọn..." Height="34" Padding="11,0" FontSize="12" Margin="6,0,0,0"/>
                <Button x:Name="CodexOpenDirBtn" Grid.Column="3" Style="{StaticResource SecondaryBtn}" Content="Mở" Height="34" Padding="11,0" FontSize="12" Margin="6,0,0,0"/>
                <Button x:Name="CodexTerminalBtn" Grid.Column="4" Style="{StaticResource SoftAccentBtn}" Content="Mở Terminal" Height="34" Padding="11,0" FontSize="12" Margin="6,0,0,0"/>
                <Border Grid.Column="5" Background="#F8FAFC" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="10" Padding="9,2" Margin="8,0,0,0" VerticalAlignment="Center">
                  <TextBlock x:Name="CodexStateText" Text="Đang kiểm tra Codex CLI..." FontSize="11.5" FontWeight="SemiBold" Foreground="#059669"/>
                </Border>
              </Grid>

              <DockPanel Margin="0,0,0,6">
                <StackPanel DockPanel.Dock="Right" Orientation="Horizontal">
                  <Button x:Name="PresetConfigBtn" Style="{StaticResource SoftAccentBtn}" Content="Kiểm tra cấu hình" Height="27" Padding="10,0" FontSize="11.5" Margin="0,0,5,0"/>
                  <Button x:Name="PresetSkillBtn" Style="{StaticResource SoftAccentBtn}" Content="Sửa kỹ năng" Height="27" Padding="10,0" FontSize="11.5" Margin="0,0,5,0"/>
                  <Button x:Name="PresetFixBtn" Style="{StaticResource SoftAccentBtn}" Content="Tự tìm &amp; sửa lỗi" Height="27" Padding="10,0" FontSize="11.5"/>
                </StackPanel>
                <TextBlock Text="Yêu cầu tiếng Việt cho Codex CLI" FontSize="13" FontWeight="Bold" VerticalAlignment="Center"/>
              </DockPanel>

              <TextBox x:Name="CodexPromptBox" Style="{StaticResource ModernMultilineInput}" Height="66" TextWrapping="Wrap"/>

              <DockPanel Margin="0,10,0,0">
                <StackPanel DockPanel.Dock="Right" Orientation="Horizontal">
                  <Button x:Name="CodexClearBtn" Style="{StaticResource SecondaryBtn}" Content="Xóa kết quả" Height="34" Padding="12,0" FontSize="12" Margin="0,0,6,0"/>
                  <Button x:Name="CodexStopBtn" Style="{StaticResource SoftDangerBtn}" Content="Dừng" MinWidth="74" Height="34" Padding="12,0" FontSize="12" Margin="0,0,6,0" IsEnabled="False"/>
                  <Button x:Name="CodexRunBtn" Style="{StaticResource PrimaryBtn}" Content="▶ Thực hiện bằng Codex" MinWidth="172" Height="34" Padding="14,0" FontSize="12.5"/>
                </StackPanel>
                <CheckBox x:Name="CodexWriteCheck" Content="Cho phép Codex sửa tệp trực tiếp" IsChecked="True" VerticalAlignment="Center" FontSize="12.5" FontWeight="Medium" Foreground="#334155"/>
              </DockPanel>
            </StackPanel>
          </Border>

          <!-- Spacious Streaming Output Card -->
          <Border Grid.Row="1" Style="{StaticResource CardBorder}" Padding="16,12">
            <DockPanel>
              <DockPanel DockPanel.Dock="Top" Margin="0,0,0,6">
                <Button x:Name="CodexRefreshBtn" DockPanel.Dock="Right" Style="{StaticResource SecondaryBtn}" Content="Làm mới" Height="28" Padding="11,0" FontSize="11.5"/>
                <TextBlock Text="Kết quả thực hiện" FontSize="13.5" FontWeight="Bold" VerticalAlignment="Center"/>
              </DockPanel>
              <TextBox x:Name="CodexOutputBox" Style="{StaticResource ModernMultilineInput}" FontSize="13" Background="#F8FAFC" BorderBrush="#E2E8F0" TextWrapping="Wrap"/>
            </DockPanel>
          </Border>
        </Grid>

        <!-- VIEW E: COMPACT SYSTEM, UPDATE & SAFE DANGER ZONE (Zero-Scroll) -->
        <ScrollViewer x:Name="ViewDiagnostics" VerticalScrollBarVisibility="Auto" Padding="0,0,6,0" Visibility="Collapsed">
          <StackPanel>
            <!-- Top 2-Column Row: App Update + Pre-flight System Check -->
            <UniformGrid Columns="2" Margin="0,0,0,12">
              <Border Style="{StaticResource CardBorder}" Padding="16,13" Margin="0,0,6,0">
                <DockPanel>
                  <Button x:Name="DiagCheckUpdateBtn" DockPanel.Dock="Bottom" Style="{StaticResource PrimaryBtn}" Content="↻ Kiểm tra &amp; Cập nhật phiên bản" Height="34" FontSize="12.5" HorizontalAlignment="Stretch" Margin="0,12,0,0"/>
                  <StackPanel>
                    <TextBlock Text="Cập nhật Em Trợ Lý từ GitHub" FontSize="14" FontWeight="Bold"/>
                    <TextBlock x:Name="DiagUpdateStatusText" Text="Kiểm tra bản phát hành mới nhất, đối chiếu mã SHA-256 và nâng cấp tự động (giữ nguyên dữ liệu &amp; bản quyền)." FontSize="12" Foreground="#64748B" Margin="0,4,0,0" TextWrapping="Wrap"/>
                  </StackPanel>
                </DockPanel>
              </Border>

              <Border Style="{StaticResource CardBorder}" Padding="16,13" Margin="6,0,0,0">
                <DockPanel>
                  <Button x:Name="RunPreflightBtn" DockPanel.Dock="Bottom" Style="{StaticResource SoftAccentBtn}" Content="Kiểm tra hệ thống ngay" Height="34" FontSize="12.5" HorizontalAlignment="Stretch" Margin="0,12,0,0"/>
                  <StackPanel>
                    <TextBlock Text="Kiểm tra máy &amp; kết nối mạng" FontSize="14" FontWeight="Bold"/>
                    <StackPanel x:Name="PreflightListPanel" Margin="0,4,0,0">
                      <TextBlock Text="Quét nhanh Windows x64, ổ đĩa trống và đường truyền tới Telegram / AI / Node.js." FontSize="12" Foreground="#64748B" TextWrapping="Wrap"/>
                    </StackPanel>
                  </StackPanel>
                </DockPanel>
              </Border>
            </UniformGrid>

            <!-- Unified Recovery, Support & License Management Grid -->
            <Border Style="{StaticResource CardBorder}" Padding="16,13" Margin="0,0,0,12">
              <StackPanel>
                <TextBlock Text="Công cụ khôi phục, Hỗ trợ kỹ thuật &amp; Bản quyền" FontSize="14" FontWeight="Bold" Margin="0,0,0,3"/>
                <TextBlock Text="Giữ nguyên lịch sử &amp; dữ liệu cấu hình · Báo cáo hỗ trợ tự động ẩn toàn bộ mã bí mật." FontSize="12" Foreground="#64748B" Margin="0,0,0,11"/>
                <UniformGrid Columns="3">
                  <Button x:Name="DiagAutoHealBtn" Style="{StaticResource PrimaryBtn}" Content="✨ Tự sửa lỗi bằng Codex" Height="35" FontSize="12" Padding="8,0" Margin="0,0,5,8"/>
                  <Button x:Name="DiagRestartBtn" Style="{StaticResource SecondaryBtn}" Content="Khởi động lại Gateway" Height="35" FontSize="12" Padding="8,0" Margin="4,0,4,8"/>
                  <Button x:Name="DiagZaloQrBtn" Style="{StaticResource SoftAccentBtn}" Content="Lấy mã QR Zalo" Height="35" FontSize="12" Padding="8,0" Margin="5,0,0,8"/>
                  <Button x:Name="DiagZaloBtn" Style="{StaticResource SecondaryBtn}" Content="Cài / Đồng bộ Zalo" Height="35" FontSize="12" Padding="8,0" Margin="0,0,5,8"/>
                  <Button x:Name="DiagCodexBtn" Style="{StaticResource SecondaryBtn}" Content="Cài / Sửa Antigravity" Height="35" FontSize="12" Padding="8,0" Margin="4,0,4,8"/>
                  <Button x:Name="DiagExportBtn" Style="{StaticResource SoftAccentBtn}" Content="Xuất báo cáo (.txt)" Height="35" FontSize="12" Padding="8,0" Margin="5,0,0,8"/>
                  <Button x:Name="DiagShortcutBtn" Style="{StaticResource SecondaryBtn}" Content="Tạo lối tắt Desktop" Height="35" FontSize="12" Padding="8,0" Margin="0,0,5,0"/>
                  <Button x:Name="DiagChangeLicenseBtn" Style="{StaticResource SecondaryBtn}" Content="Đổi khóa bản quyền" Height="35" FontSize="12" Padding="8,0" Margin="4,0,4,0"/>
                  <Button x:Name="DiagSignOutLicenseBtn" Style="{StaticResource SoftDangerBtn}" Content="Thoát bản quyền" Height="35" FontSize="12" Padding="8,0" Margin="5,0,0,0"/>
                </UniformGrid>
              </StackPanel>
            </Border>

            <!-- Single Consolidated Safe Danger Zone (Only Place in App to Prevent Accidental Resets) -->
            <Border Background="#FEF2F2" BorderBrush="#FECACA" BorderThickness="1" CornerRadius="12" Padding="16,12">
              <DockPanel>
                <StackPanel DockPanel.Dock="Right" Orientation="Horizontal" VerticalAlignment="Center" Margin="12,0,0,0">
                  <Button x:Name="DiagUninstallBtn" Style="{StaticResource SecondaryBtn}" Content="Gỡ trợ lý cũ" Height="35" Padding="13,0" FontSize="12" Margin="0,0,8,0"/>
                  <Button x:Name="DiagResetAllBtn" Style="{StaticResource DangerBtn}" Content="↺ Reset từ đầu" Height="35" Padding="15,0" FontSize="12.5"/>
                </StackPanel>
                <StackPanel VerticalAlignment="Center">
                  <TextBlock Text="Khu vực đặt lại hệ thống (Gỡ trợ lý / Reset trắng như máy mới)" FontSize="13.5" FontWeight="Bold" Foreground="#991B1B"/>
                  <TextBlock Text="Gỡ trợ lý cũ giữ lại Codex &amp; IDE · Reset từ đầu xóa sạch 100% dữ liệu, môi trường riêng &amp; bản quyền như máy mới." FontSize="11.5" Foreground="#B91C1C" Margin="0,2,0,0" TextWrapping="Wrap"/>
                </StackPanel>
              </DockPanel>
            </Border>
          </StackPanel>
        </ScrollViewer>

        <!-- VIEW G: MODULAR STEP-BY-STEP COMPONENT INSTALLER (Aligned 5-Column Catalog Cards) -->
        <ScrollViewer x:Name="ViewModular" VerticalScrollBarVisibility="Auto" Padding="0,0,6,0" Visibility="Collapsed">
          <StackPanel>
            <!-- Top Info & Shared Model Selector -->
            <Border Style="{StaticResource CardBorder}" Padding="16,12" Margin="0,0,0,10">
              <Grid>
                <Grid.ColumnDefinitions>
                  <ColumnDefinition Width="*"/>
                  <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>
                <StackPanel Grid.Column="0" VerticalAlignment="Center" Margin="0,0,14,0">
                  <TextBlock Text="Cài đặt thủ công từng thành phần độc lập" FontSize="14.5" FontWeight="Bold" Foreground="#0F172A"/>
                  <TextBlock Text="Phần 1, 2, 3 dùng thẳng Token codex.anhlaptrinh.vn đã kích hoạt (không cần Telegram)." FontSize="12" Foreground="#64748B" Margin="0,2,0,0" TextWrapping="Wrap"/>
                </StackPanel>
                <StackPanel Grid.Column="1" Orientation="Horizontal" VerticalAlignment="Center">
                  <TextBlock Text="Model:" FontSize="12.5" FontWeight="SemiBold" Foreground="#334155" VerticalAlignment="Center" Margin="0,0,6,0"/>
                  <ComboBox x:Name="ModModelBox" Style="{StaticResource ModernComboBox}" Width="140" Height="34" Margin="0,0,8,0"/>
                  <Button x:Name="ModSelectAllBtn" Style="{StaticResource SecondaryBtn}" Content="Chọn phần 1–3" Height="34" Padding="11,0" FontSize="12" Margin="0,0,6,0"/>
                  <Button x:Name="ModRefreshBtn" Style="{StaticResource SoftAccentBtn}" Content="Làm mới" Height="34" Padding="11,0" FontSize="12"/>
                </StackPanel>
              </Grid>
            </Border>

            <!-- Inline Modular Progress Card (Stays inside ViewModular — shows ONLY the running component(s)) -->
            <Border x:Name="ModProgressCard" Background="#EFF6FF" BorderBrush="#BFDBFE" BorderThickness="1" CornerRadius="12" Padding="16,13" Margin="0,0,0,10" Visibility="Collapsed">
              <StackPanel>
                <DockPanel Margin="0,0,0,8">
                  <TextBlock x:Name="ModProgressPercentText" DockPanel.Dock="Right" Text="0%" FontSize="14.5" FontWeight="Bold" Foreground="#2563EB" VerticalAlignment="Center" Margin="10,0,0,0"/>
                  <WrapPanel Orientation="Horizontal" VerticalAlignment="Center">
                    <Border x:Name="ModActiveCompPill" Background="#DBEAFE" BorderBrush="#93C5FD" BorderThickness="1" CornerRadius="10" Padding="9,2" Margin="0,0,8,2" VerticalAlignment="Center">
                      <TextBlock x:Name="ModActiveCompText" Text="Đang cài phần đã chọn" FontSize="11.5" FontWeight="Bold" Foreground="#1D4ED8"/>
                    </Border>
                    <TextBlock x:Name="ModProgressStatusText" Text="Đang chuẩn bị..." FontSize="13.5" FontWeight="Bold" Foreground="#0F172A" TextWrapping="Wrap" VerticalAlignment="Center"/>
                  </WrapPanel>
                </DockPanel>
                <ProgressBar x:Name="ModProgressBar" Style="{StaticResource ModernProgressBar}" Minimum="0" Maximum="100" Value="0"/>
                <TextBlock x:Name="ModProgressSubText" Text="Đang thực hiện riêng phần đã chọn ngay tại đây · Có thể bấm Dừng lại bất cứ lúc nào." FontSize="11.5" Foreground="#475569" Margin="0,6,0,0" TextWrapping="Wrap"/>
              </StackPanel>
            </Border>

            <!-- Inline Modular Error & Diagnostics Card (Stays inside ViewModular) -->
            <Border x:Name="ModFailureActions" Background="#FFFFFF" BorderBrush="#FCA5A5" BorderThickness="1.5" CornerRadius="12" Padding="16,13" Margin="0,0,0,10" Visibility="Collapsed">
              <StackPanel>
                <DockPanel Margin="0,0,0,8">
                  <StackPanel DockPanel.Dock="Right" Orientation="Horizontal" VerticalAlignment="Center">
                    <Button x:Name="ModCopyErrorBtn" Style="{StaticResource SecondaryBtn}" Content="Sao chép lỗi" Height="30" Padding="10,0" FontSize="12" Margin="0,0,6,0"/>
                    <Button x:Name="ModOpenCodexBtn" Style="{StaticResource SoftAccentBtn}" Content="Mở Công cụ Codex CLI →" Height="30" Padding="10,0" FontSize="12"/>
                  </StackPanel>
                  <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
                    <Border Background="#FEF2F2" BorderBrush="#FECACA" BorderThickness="1" CornerRadius="10" Padding="9,2" Margin="0,0,8,0">
                      <StackPanel Orientation="Horizontal">
                        <Ellipse Width="7" Height="7" Fill="#DC2626" VerticalAlignment="Center" Margin="0,0,6,0"/>
                        <TextBlock Text="SỰ CỐ THÀNH PHẦN" FontSize="11" FontWeight="Bold" Foreground="#B91C1C" VerticalAlignment="Center"/>
                      </StackPanel>
                    </Border>
                    <Border Background="#FFFBEB" BorderBrush="#FDE68A" BorderThickness="1" CornerRadius="10" Padding="8,2" VerticalAlignment="Center">
                      <TextBlock x:Name="ModErrorStepText" Text="Cần kiểm tra" FontSize="11.5" FontWeight="SemiBold" Foreground="#B45309"/>
                    </Border>
                  </StackPanel>
                </DockPanel>
                <TextBlock x:Name="ModErrorSummaryHeading" Text="Không hoàn tất được thành phần đã chọn." FontSize="13" FontWeight="Bold" Foreground="#991B1B" TextWrapping="Wrap" Margin="0,0,0,6"/>
                <Border Background="#FFF8F8" BorderBrush="#FECACA" BorderThickness="1" CornerRadius="8" Padding="2" Margin="0,0,0,10">
                  <TextBox x:Name="ModErrorDetailBox" FontFamily="Segoe UI" FontSize="12" Foreground="#1E293B" Background="Transparent" BorderThickness="0" TextWrapping="Wrap" MaxHeight="110" Padding="10,6"/>
                </Border>
                <UniformGrid Columns="3">
                  <Button x:Name="ModRetryBtn" Style="{StaticResource PrimaryBtn}" Content="Thử cài lại phần này" Padding="8,0" Margin="0,0,6,0"/>
                  <Button x:Name="ModAutoHealBtn" Style="{StaticResource SoftAccentBtn}" Content="Tự sửa lỗi bằng Codex" Padding="8,0" Margin="3,0,3,0"/>
                  <Button x:Name="ModExportBtn" Style="{StaticResource SecondaryBtn}" Content="Xuất báo cáo (.txt)" Padding="8,0" Margin="6,0,0,0"/>
                </UniformGrid>
              </StackPanel>
            </Border>

            <!-- Component 1: Codex CLI -->
            <Border Style="{StaticResource CardBorder}" Padding="16,11" Margin="0,0,0,8">
              <Grid>
                <Grid.ColumnDefinitions>
                  <ColumnDefinition Width="28"/>
                  <ColumnDefinition Width="44"/>
                  <ColumnDefinition Width="*"/>
                  <ColumnDefinition Width="Auto"/>
                  <ColumnDefinition Width="172"/>
                </Grid.ColumnDefinitions>
                <CheckBox x:Name="ModCheck1" Grid.Column="0" IsChecked="True" VerticalAlignment="Center"/>
                <Border Grid.Column="1" Width="32" Height="32" CornerRadius="8" Background="#EFF6FF" BorderBrush="#DBEAFE" BorderThickness="1" HorizontalAlignment="Left" VerticalAlignment="Center">
                  <TextBlock Text="01" FontSize="12" FontWeight="Bold" Foreground="#2563EB" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                </Border>
                <StackPanel Grid.Column="2" VerticalAlignment="Center" Margin="0,0,12,0">
                  <TextBlock Text="1. Codex CLI riêng (codex)" FontSize="14" FontWeight="Bold" Foreground="#0F172A"/>
                  <TextBlock x:Name="ModDetail1" Text="Giải nén &amp; cấu hình lệnh codex chuẩn codex.anhlaptrinh.vn/v1 (~20 giây, không cần Telegram)." FontSize="12" Foreground="#64748B" Margin="0,3,0,0" TextWrapping="Wrap"/>
                </StackPanel>
                <Border x:Name="ModBadge1" Grid.Column="3" MinWidth="102" Background="#F1F5F9" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="12" Padding="10,4" Margin="0,0,12,0" HorizontalAlignment="Right" VerticalAlignment="Center">
                  <TextBlock x:Name="ModBadgeText1" Text="○ Chưa cài" FontSize="11.5" FontWeight="Bold" Foreground="#475569" HorizontalAlignment="Center"/>
                </Border>
                <Button x:Name="ModInstall1Btn" Grid.Column="4" Style="{StaticResource SoftAccentBtn}" Content="Cài phần này" MinWidth="164" Height="36" Padding="10,0" HorizontalAlignment="Stretch" VerticalAlignment="Center"/>
              </Grid>
            </Border>

            <!-- Component 2: Antigravity IDE -->
            <Border Style="{StaticResource CardBorder}" Padding="16,11" Margin="0,0,0,8">
              <Grid>
                <Grid.ColumnDefinitions>
                  <ColumnDefinition Width="28"/>
                  <ColumnDefinition Width="44"/>
                  <ColumnDefinition Width="*"/>
                  <ColumnDefinition Width="Auto"/>
                  <ColumnDefinition Width="172"/>
                </Grid.ColumnDefinitions>
                <CheckBox x:Name="ModCheck2" Grid.Column="0" IsChecked="False" VerticalAlignment="Center"/>
                <Border Grid.Column="1" Width="32" Height="32" CornerRadius="8" Background="#EFF6FF" BorderBrush="#DBEAFE" BorderThickness="1" HorizontalAlignment="Left" VerticalAlignment="Center">
                  <TextBlock Text="02" FontSize="12" FontWeight="Bold" Foreground="#2563EB" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                </Border>
                <StackPanel Grid.Column="2" VerticalAlignment="Center" Margin="0,0,12,0">
                  <TextBlock Text="2. Antigravity IDE riêng" FontSize="14" FontWeight="Bold" Foreground="#0F172A"/>
                  <TextBlock x:Name="ModDetail2" Text="Kiểm tra hoặc tải bộ cài chính thức Google Antigravity IDE (~190 MB, xác thực chữ ký số Google LLC)." FontSize="12" Foreground="#64748B" Margin="0,3,0,0" TextWrapping="Wrap"/>
                </StackPanel>
                <Border x:Name="ModBadge2" Grid.Column="3" MinWidth="102" Background="#F1F5F9" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="12" Padding="10,4" Margin="0,0,12,0" HorizontalAlignment="Right" VerticalAlignment="Center">
                  <TextBlock x:Name="ModBadgeText2" Text="○ Chưa cài" FontSize="11.5" FontWeight="Bold" Foreground="#475569" HorizontalAlignment="Center"/>
                </Border>
                <Button x:Name="ModInstall2Btn" Grid.Column="4" Style="{StaticResource SoftAccentBtn}" Content="Cài phần này" MinWidth="164" Height="36" Padding="10,0" HorizontalAlignment="Stretch" VerticalAlignment="Center"/>
              </Grid>
            </Border>

            <!-- Component 2B: Antigravity Runtime CLI Update / Supplement (agy.exe) -->
            <Border x:Name="ModAgyCliCard" Style="{StaticResource CardBorder}" Padding="16,11" Margin="0,0,0,8" Visibility="Collapsed">
              <Grid>
                <Grid.ColumnDefinitions>
                  <ColumnDefinition Width="28"/>
                  <ColumnDefinition Width="44"/>
                  <ColumnDefinition Width="*"/>
                  <ColumnDefinition Width="Auto"/>
                  <ColumnDefinition Width="172"/>
                </Grid.ColumnDefinitions>
                <CheckBox x:Name="ModCheckAgyCli" Grid.Column="0" IsChecked="False" VerticalAlignment="Center"/>
                <Border Grid.Column="1" Width="32" Height="32" CornerRadius="8" Background="#EFF6FF" BorderBrush="#DBEAFE" BorderThickness="1" HorizontalAlignment="Left" VerticalAlignment="Center">
                  <TextBlock Text="CLI" FontSize="11" FontWeight="Bold" Foreground="#2563EB" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                </Border>
                <StackPanel Grid.Column="2" VerticalAlignment="Center" Margin="0,0,12,0">
                  <TextBlock Text="Cập nhật Antigravity Runtime CLI (agy.exe)" FontSize="14" FontWeight="Bold" Foreground="#0F172A"/>
                  <TextBlock x:Name="ModDetailAgyCli" Text="Tải / cập nhật riêng agy.exe (~234 MB) để mở Antigravity không lỗi 'Download stalled 30000ms' mà không cần cài lại IDE." FontSize="12" Foreground="#64748B" Margin="0,3,0,0" TextWrapping="Wrap"/>
                </StackPanel>
                <Border x:Name="ModBadgeAgyCli" Grid.Column="3" MinWidth="102" Background="#F1F5F9" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="12" Padding="10,4" Margin="0,0,12,0" HorizontalAlignment="Right" VerticalAlignment="Center">
                  <TextBlock x:Name="ModBadgeTextAgyCli" Text="○ Chưa có" FontSize="11.5" FontWeight="Bold" Foreground="#475569" HorizontalAlignment="Center"/>
                </Border>
                <Button x:Name="ModInstallAgyCliBtn" Grid.Column="4" Style="{StaticResource SoftAccentBtn}" Content="Cập nhật bổ sung" MinWidth="164" Height="36" Padding="10,0" HorizontalAlignment="Stretch" VerticalAlignment="Center"/>
              </Grid>
            </Border>

            <!-- Component 3: Codex Extension in Antigravity -->
            <Border Style="{StaticResource CardBorder}" Padding="16,11" Margin="0,0,0,8">
              <Grid>
                <Grid.ColumnDefinitions>
                  <ColumnDefinition Width="28"/>
                  <ColumnDefinition Width="44"/>
                  <ColumnDefinition Width="*"/>
                  <ColumnDefinition Width="Auto"/>
                  <ColumnDefinition Width="172"/>
                </Grid.ColumnDefinitions>
                <CheckBox x:Name="ModCheck3" Grid.Column="0" IsChecked="False" VerticalAlignment="Center"/>
                <Border Grid.Column="1" Width="32" Height="32" CornerRadius="8" Background="#EFF6FF" BorderBrush="#DBEAFE" BorderThickness="1" HorizontalAlignment="Left" VerticalAlignment="Center">
                  <TextBlock Text="03" FontSize="12" FontWeight="Bold" Foreground="#2563EB" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                </Border>
                <StackPanel Grid.Column="2" VerticalAlignment="Center" Margin="0,0,12,0">
                  <TextBlock Text="3. Codex Extension trong Antigravity" FontSize="14" FontWeight="Bold" Foreground="#0F172A"/>
                  <TextBlock x:Name="ModDetail3" Text="Cài tiện ích openai.chatgpt trực tiếp vào Antigravity IDE chuẩn trên máy (tương thích sẵn như cài tay)." FontSize="12" Foreground="#64748B" Margin="0,3,0,0" TextWrapping="Wrap"/>
                </StackPanel>
                <Border x:Name="ModBadge3" Grid.Column="3" MinWidth="102" Background="#F1F5F9" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="12" Padding="10,4" Margin="0,0,12,0" HorizontalAlignment="Right" VerticalAlignment="Center">
                  <TextBlock x:Name="ModBadgeText3" Text="○ Chưa cài" FontSize="11.5" FontWeight="Bold" Foreground="#475569" HorizontalAlignment="Center"/>
                </Border>
                <Button x:Name="ModInstall3Btn" Grid.Column="4" Style="{StaticResource SoftAccentBtn}" Content="Cài phần này" MinWidth="164" Height="36" Padding="10,0" HorizontalAlignment="Stretch" VerticalAlignment="Center"/>
              </Grid>
            </Border>

            <!-- Component 4: OpenClaw + Optional Zalo -->
            <Border Style="{StaticResource CardBorder}" Padding="16,11">
              <StackPanel>
                <Grid>
                  <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="28"/>
                    <ColumnDefinition Width="44"/>
                    <ColumnDefinition Width="*"/>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="172"/>
                  </Grid.ColumnDefinitions>
                  <CheckBox x:Name="ModCheck4" Grid.Column="0" IsChecked="False" VerticalAlignment="Center"/>
                  <Border Grid.Column="1" Width="32" Height="32" CornerRadius="8" Background="#EFF6FF" BorderBrush="#DBEAFE" BorderThickness="1" HorizontalAlignment="Left" VerticalAlignment="Center">
                    <TextBlock Text="04" FontSize="12" FontWeight="Bold" Foreground="#2563EB" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                  </Border>
                  <StackPanel Grid.Column="2" VerticalAlignment="Center" Margin="0,0,12,0">
                    <TextBlock Text="4. Em Trợ Lý (OpenClaw, Telegram &amp; Zalo)" FontSize="14" FontWeight="Bold" Foreground="#0F172A"/>
                    <TextBlock x:Name="ModDetail4" Text="Cài đặt Node.js, Python, FFmpeg, OpenClaw 2026.12.12 &amp; Gateway Watchdog (Gateway Token mặc định: emtroly · Telegram tùy chọn)." FontSize="12" Foreground="#64748B" Margin="0,3,0,0" TextWrapping="Wrap"/>
                    <Button x:Name="ModConfig4Btn" Style="{StaticResource SecondaryBtn}" Content="Sửa cấu hình Telegram / Model →" Height="26" Padding="10,0" FontSize="11.5" HorizontalAlignment="Left" Margin="0,5,0,0" Visibility="Collapsed"/>
                  </StackPanel>
                  <Border x:Name="ModBadge4" Grid.Column="3" MinWidth="102" Background="#F1F5F9" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="12" Padding="10,4" Margin="0,0,12,0" HorizontalAlignment="Right" VerticalAlignment="Center">
                    <TextBlock x:Name="ModBadgeText4" Text="○ Chưa cài" FontSize="11.5" FontWeight="Bold" Foreground="#475569" HorizontalAlignment="Center"/>
                  </Border>
                  <Button x:Name="ModInstall4Btn" Grid.Column="4" Style="{StaticResource SoftAccentBtn}" Content="Cài phần này" MinWidth="164" Height="36" Padding="10,0" HorizontalAlignment="Stretch" VerticalAlignment="Center"/>
                </Grid>

                <!-- Inline Telegram Fields for OpenClaw Modular Setup (Smart Auto-Collapsed Until Checked) -->
                <Border x:Name="ModOpenClawInputsBox" Background="#F8FAFC" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="10" Padding="14,12" Margin="72,12,0,0" Visibility="Collapsed">
                  <StackPanel>
                    <DockPanel Margin="0,0,0,10">
                      <CheckBox x:Name="ModZaloCheck" DockPanel.Dock="Right" Content="Kèm plugin Zalo QR (/zaloqr)" IsChecked="True" FontSize="12" FontWeight="SemiBold" Foreground="#0F172A" VerticalAlignment="Center"/>
                      <TextBlock Text="Cấu hình OpenClaw (Gateway Token cố định: emtroly · Telegram tùy chọn, có thể để trống):" FontSize="12.5" FontWeight="Bold" Foreground="#334155" VerticalAlignment="Center"/>
                    </DockPanel>
                    <Grid Margin="0,0,0,10">
                      <Grid.ColumnDefinitions>
                        <ColumnDefinition Width="165"/>
                        <ColumnDefinition Width="10"/>
                        <ColumnDefinition Width="*"/>
                        <ColumnDefinition Width="10"/>
                        <ColumnDefinition Width="144"/>
                      </Grid.ColumnDefinitions>
                      <StackPanel Grid.Column="0">
                        <TextBlock Text="OpenClaw Gateway Token" FontSize="11.5" FontWeight="SemiBold" Foreground="#475569" Margin="0,0,0,4"/>
                        <TextBox x:Name="ModGatewayTokenBox" Style="{StaticResource ModernInput}" Height="34" Text="emtroly" IsEnabled="False" Background="#F1F5F9" Foreground="#334155"/>
                      </StackPanel>
                      <StackPanel Grid.Column="2">
                        <TextBlock Text="Telegram Bot Token (tùy chọn — bỏ trống được)" FontSize="11.5" FontWeight="SemiBold" Foreground="#475569" Margin="0,0,0,4"/>
                        <PasswordBox x:Name="ModTokenPwdBox" Style="{StaticResource ModernPassword}" Height="34"/>
                      </StackPanel>
                      <Button x:Name="ModAutoFetchBtn" Grid.Column="4" Style="{StaticResource SecondaryBtn}" Content="Lấy ID tự động" Height="34" Padding="10,0" FontSize="12" VerticalAlignment="Bottom"/>
                    </Grid>
                    <Grid Margin="0,0,0,4">
                      <Grid.ColumnDefinitions>
                        <ColumnDefinition Width="*"/>
                        <ColumnDefinition Width="12"/>
                        <ColumnDefinition Width="*"/>
                      </Grid.ColumnDefinitions>
                      <StackPanel Grid.Column="0">
                        <TextBlock Text="Telegram Owner IDs (số dương)" FontSize="11.5" FontWeight="SemiBold" Foreground="#475569" Margin="0,0,0,4"/>
                        <TextBox x:Name="ModOwnersBox" Style="{StaticResource ModernInput}" Height="34"/>
                      </StackPanel>
                      <StackPanel Grid.Column="2">
                        <TextBlock Text="Telegram Group IDs (tùy chọn — không cần tag/mention)" FontSize="11.5" FontWeight="SemiBold" Foreground="#475569" Margin="0,0,0,4"/>
                        <TextBox x:Name="ModGroupBox" Style="{StaticResource ModernInput}" Height="34" ToolTip="Có thể nhập nhiều ID nhóm âm, cách nhau bằng dấu phẩy. Tất cả nhóm đã khai báo sẽ trả lời mà không cần @mention hoặc tag bot."/>
                      </StackPanel>
                    </Grid>
                    <TextBlock x:Name="ModTgStatusNote" Text="" FontSize="11.5" Foreground="#065F46" Margin="0,4,0,0" TextWrapping="Wrap" Visibility="Collapsed"/>
                  </StackPanel>
                </Border>
              </StackPanel>
            </Border>
          </StackPanel>
        </ScrollViewer>

        <!-- VIEW H: EXTENSIBLE APP STORE (Driven by profiles/apps-catalog.json) -->
        <ScrollViewer x:Name="ViewStore" VerticalScrollBarVisibility="Auto" Padding="0,0,6,0" Visibility="Collapsed">
          <StackPanel>
            <!-- Filter Pills + Search Input + GitHub Skill Sync + Refresh -->
            <Grid Margin="0,0,0,14">
              <Grid.ColumnDefinitions>
                <ColumnDefinition Width="*"/>
                <ColumnDefinition Width="170"/>
                <ColumnDefinition Width="Auto"/>
                <ColumnDefinition Width="Auto"/>
              </Grid.ColumnDefinitions>
              <WrapPanel x:Name="StoreFilterPanel" Grid.Column="0" VerticalAlignment="Center" Margin="0,0,10,0"/>
              <Border Grid.Column="1" Height="34" Background="#FFFFFF" BorderBrush="#CBD5E1" BorderThickness="1" CornerRadius="17" Padding="12,0" VerticalAlignment="Center">
                <Grid>
                  <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="20"/>
                    <ColumnDefinition Width="*"/>
                  </Grid.ColumnDefinitions>
                  <Path Grid.Column="0" Data="M 8,2 A 6,6 0 1,0 8,14 A 6,6 0 1,0 8,2 M 12.5,12.5 L 16.5,16.5" Stroke="#94A3B8" StrokeThickness="1.6" Width="13" Height="13" Stretch="Uniform" VerticalAlignment="Center"/>
                  <Grid Grid.Column="1">
                    <TextBlock x:Name="StoreSearchPlaceholder" Text="Tìm ứng dụng / skill..." FontSize="12" Foreground="#94A3B8" VerticalAlignment="Center" IsHitTestVisible="False"/>
                    <TextBox x:Name="StoreSearchBox" Background="Transparent" BorderThickness="0" FontSize="12.5" Foreground="#0F172A" VerticalContentAlignment="Center"/>
                  </Grid>
                </Grid>
              </Border>
              <Button x:Name="StoreSyncGitHubBtn" Grid.Column="2" Style="{StaticResource SoftAccentBtn}" Content="↻ Cập nhật Skill từ GitHub" Height="34" Padding="12,0" FontSize="12" Margin="8,0,0,0" VerticalAlignment="Center" ToolTip="Tải trực tiếp bộ kỹ năng mới nhất từ github.com/nhuanlaptrinh/skills và đồng bộ vào Em Trợ Lý, Codex CLI &amp; Antigravity IDE"/>
              <Button x:Name="StoreRefreshBtn" Grid.Column="3" Style="{StaticResource SecondaryBtn}" Content="Làm mới" Height="34" Padding="11,0" FontSize="12" Margin="6,0,0,0" VerticalAlignment="Center"/>
            </Grid>

            <!-- Compact Highlighted Combo Banner -->
            <Border x:Name="StoreComboBanner" Background="#EFF6FF" BorderBrush="#BFDBFE" BorderThickness="1" CornerRadius="12" Padding="16,13" Margin="0,0,0,14">
              <Grid>
                <Grid.ColumnDefinitions>
                  <ColumnDefinition Width="*"/>
                  <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>
                <StackPanel Grid.Column="0" VerticalAlignment="Center" Margin="0,0,12,0">
                  <StackPanel Orientation="Horizontal">
                    <TextBlock x:Name="StoreComboTitle" Text="Bộ Công Cụ Lập Trình AI (Trọn gói 3 trong 1)" FontSize="14" FontWeight="Bold" Foreground="#1E3A8A"/>
                    <Border Background="#DBEAFE" CornerRadius="6" Padding="6,1" Margin="8,0,0,0" VerticalAlignment="Center">
                      <TextBlock x:Name="StoreComboBadge" Text="GÓI GỘP" FontSize="9.5" FontWeight="Bold" Foreground="#1D4ED8"/>
                    </Border>
                  </StackPanel>
                  <TextBlock x:Name="StoreComboDesc" Text="Cài gộp Codex CLI + Antigravity IDE + Codex Extension tự động trong 1 lần bấm" FontSize="12.5" Foreground="#3B82F6" Margin="0,2,0,0" TextWrapping="Wrap"/>
                </StackPanel>
                <Button x:Name="StoreComboBtn" Grid.Column="1" Style="{StaticResource PrimaryBtn}" Content="Cài trọn gói (3 trong 1)" Height="34" Padding="16,0" VerticalAlignment="Center"/>
              </Grid>
            </Border>

            <!-- Inline 6-slot .env API Key Editor for every app in Kho ung dung -->
            <Border x:Name="StoreAppEnvPanel" Style="{StaticResource CardBorder}" Padding="18,15" Margin="0,0,0,14" Visibility="Collapsed">
              <StackPanel>
                <DockPanel Margin="0,0,0,4">
                  <Button x:Name="StoreAppEnvCloseBtn" DockPanel.Dock="Right" Style="{StaticResource SecondaryBtn}" Content="Đóng" Height="32" Padding="12,0" FontSize="12"/>
                  <StackPanel>
                    <TextBlock x:Name="StoreAppEnvTitle" Text="API Key &amp; Base URL ứng dụng (.env)" FontSize="15" FontWeight="Bold" Foreground="#0F172A"/>
                    <TextBlock x:Name="StoreAppEnvSubtitle" Text="Quản lý 6 cặp API Key và 6 cặp Base URL kết nối ứng dụng ngoài. Có thể sửa tên biến và thay đổi giá trị bất cứ lúc nào." FontSize="12" Foreground="#64748B" Margin="0,2,0,0" TextWrapping="Wrap"/>
                  </StackPanel>
                </DockPanel>

                <TextBlock x:Name="StoreAppEnvStatusText" Text="" FontSize="12" Foreground="#2563EB" Margin="0,2,0,8" TextWrapping="Wrap"/>

                <DockPanel Margin="0,2,0,8">
                  <CheckBox x:Name="StoreAppEnvShowCheck" DockPanel.Dock="Right" Content="Hiện mã API Key" VerticalAlignment="Center" FontSize="12" Foreground="#475569"/>
                  <TextBlock x:Name="StoreAppEnvKeySectionLabel" Text="Thông tin kết nối bắt buộc" FontSize="12" FontWeight="SemiBold" Foreground="#334155" VerticalAlignment="Center"/>
                </DockPanel>

                <Grid Margin="0,0,0,4">
                  <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="210"/>
                    <ColumnDefinition Width="10"/>
                    <ColumnDefinition Width="*"/>
                    <ColumnDefinition Width="8"/>
                    <ColumnDefinition Width="60"/>
                  </Grid.ColumnDefinitions>
                  <TextBlock Grid.Column="0" Text="Tên API Key (biến .env)" FontSize="11" FontWeight="SemiBold" Foreground="#64748B"/>
                  <TextBlock Grid.Column="2" Text="Mã / Giá trị API Key" FontSize="11" FontWeight="SemiBold" Foreground="#64748B"/>
                </Grid>

                <StackPanel x:Name="StoreAppEnvKeyRow1" Margin="0,0,0,8">
                  <TextBlock x:Name="StoreAppEnvSlotLabel1" Text="API Key 1" FontSize="11" Foreground="#64748B" Margin="0,0,0,3"/>
                  <Grid>
                    <Grid.ColumnDefinitions>
                      <ColumnDefinition Width="210"/>
                      <ColumnDefinition Width="10"/>
                      <ColumnDefinition Width="*"/>
                      <ColumnDefinition Width="8"/>
                      <ColumnDefinition Width="60"/>
                    </Grid.ColumnDefinitions>
                    <TextBox x:Name="StoreAppEnvKeyName1" Grid.Column="0" Style="{StaticResource ModernInput}" Height="34" ToolTip="Tên biến môi trường (VD: META_ACCESS_TOKEN)"/>
                    <Grid Grid.Column="2">
                      <PasswordBox x:Name="StoreAppEnvKeyPwd1" Style="{StaticResource ModernPassword}" Height="34"/>
                      <TextBox x:Name="StoreAppEnvKeyPlain1" Style="{StaticResource ModernInput}" Height="34" Visibility="Collapsed"/>
                    </Grid>
                    <Button x:Name="StoreAppEnvClearBtn1" Grid.Column="4" Style="{StaticResource SecondaryBtn}" Content="Xóa" Height="34" Padding="8,0" FontSize="11.5"/>
                  </Grid>
                </StackPanel>

                <StackPanel x:Name="StoreAppEnvKeyRow2" Margin="0,0,0,8" Visibility="Collapsed">
                  <TextBlock x:Name="StoreAppEnvSlotLabel2" Text="API Key 2" FontSize="11" Foreground="#64748B" Margin="0,0,0,3"/>
                  <Grid>
                    <Grid.ColumnDefinitions>
                      <ColumnDefinition Width="210"/>
                      <ColumnDefinition Width="10"/>
                      <ColumnDefinition Width="*"/>
                      <ColumnDefinition Width="8"/>
                      <ColumnDefinition Width="60"/>
                    </Grid.ColumnDefinitions>
                    <TextBox x:Name="StoreAppEnvKeyName2" Grid.Column="0" Style="{StaticResource ModernInput}" Height="34" ToolTip="Tên biến môi trường (VD: EXTERNAL_API_KEY_2)"/>
                    <Grid Grid.Column="2">
                      <PasswordBox x:Name="StoreAppEnvKeyPwd2" Style="{StaticResource ModernPassword}" Height="34"/>
                      <TextBox x:Name="StoreAppEnvKeyPlain2" Style="{StaticResource ModernInput}" Height="34" Visibility="Collapsed"/>
                    </Grid>
                    <Button x:Name="StoreAppEnvClearBtn2" Grid.Column="4" Style="{StaticResource SecondaryBtn}" Content="Xóa" Height="34" Padding="8,0" FontSize="11.5"/>
                  </Grid>
                </StackPanel>

                <StackPanel x:Name="StoreAppEnvKeyRow3" Margin="0,0,0,8" Visibility="Collapsed">
                  <TextBlock x:Name="StoreAppEnvSlotLabel3" Text="API Key 3" FontSize="11" Foreground="#64748B" Margin="0,0,0,3"/>
                  <Grid>
                    <Grid.ColumnDefinitions>
                      <ColumnDefinition Width="210"/>
                      <ColumnDefinition Width="10"/>
                      <ColumnDefinition Width="*"/>
                      <ColumnDefinition Width="8"/>
                      <ColumnDefinition Width="60"/>
                    </Grid.ColumnDefinitions>
                    <TextBox x:Name="StoreAppEnvKeyName3" Grid.Column="0" Style="{StaticResource ModernInput}" Height="34" ToolTip="Tên biến môi trường (VD: EXTERNAL_API_KEY_3)"/>
                    <Grid Grid.Column="2">
                      <PasswordBox x:Name="StoreAppEnvKeyPwd3" Style="{StaticResource ModernPassword}" Height="34"/>
                      <TextBox x:Name="StoreAppEnvKeyPlain3" Style="{StaticResource ModernInput}" Height="34" Visibility="Collapsed"/>
                    </Grid>
                    <Button x:Name="StoreAppEnvClearBtn3" Grid.Column="4" Style="{StaticResource SecondaryBtn}" Content="Xóa" Height="34" Padding="8,0" FontSize="11.5"/>
                  </Grid>
                </StackPanel>

                <StackPanel x:Name="StoreAppEnvKeyRow4" Margin="0,0,0,8" Visibility="Collapsed">
                  <TextBlock x:Name="StoreAppEnvSlotLabel4" Text="API Key 4" FontSize="11" Foreground="#64748B" Margin="0,0,0,3"/>
                  <Grid>
                    <Grid.ColumnDefinitions>
                      <ColumnDefinition Width="210"/>
                      <ColumnDefinition Width="10"/>
                      <ColumnDefinition Width="*"/>
                      <ColumnDefinition Width="8"/>
                      <ColumnDefinition Width="60"/>
                    </Grid.ColumnDefinitions>
                    <TextBox x:Name="StoreAppEnvKeyName4" Grid.Column="0" Style="{StaticResource ModernInput}" Height="34" ToolTip="Tên biến môi trường (VD: EXTERNAL_API_KEY_4)"/>
                    <Grid Grid.Column="2">
                      <PasswordBox x:Name="StoreAppEnvKeyPwd4" Style="{StaticResource ModernPassword}" Height="34"/>
                      <TextBox x:Name="StoreAppEnvKeyPlain4" Style="{StaticResource ModernInput}" Height="34" Visibility="Collapsed"/>
                    </Grid>
                    <Button x:Name="StoreAppEnvClearBtn4" Grid.Column="4" Style="{StaticResource SecondaryBtn}" Content="Xóa" Height="34" Padding="8,0" FontSize="11.5"/>
                  </Grid>
                </StackPanel>

                <StackPanel x:Name="StoreAppEnvKeyRow5" Margin="0,0,0,8" Visibility="Collapsed">
                  <TextBlock x:Name="StoreAppEnvSlotLabel5" Text="API Key 5" FontSize="11" Foreground="#64748B" Margin="0,0,0,3"/>
                  <Grid>
                    <Grid.ColumnDefinitions>
                      <ColumnDefinition Width="210"/>
                      <ColumnDefinition Width="10"/>
                      <ColumnDefinition Width="*"/>
                      <ColumnDefinition Width="8"/>
                      <ColumnDefinition Width="60"/>
                    </Grid.ColumnDefinitions>
                    <TextBox x:Name="StoreAppEnvKeyName5" Grid.Column="0" Style="{StaticResource ModernInput}" Height="34" ToolTip="Tên biến môi trường (VD: EXTERNAL_API_KEY_5)"/>
                    <Grid Grid.Column="2">
                      <PasswordBox x:Name="StoreAppEnvKeyPwd5" Style="{StaticResource ModernPassword}" Height="34"/>
                      <TextBox x:Name="StoreAppEnvKeyPlain5" Style="{StaticResource ModernInput}" Height="34" Visibility="Collapsed"/>
                    </Grid>
                    <Button x:Name="StoreAppEnvClearBtn5" Grid.Column="4" Style="{StaticResource SecondaryBtn}" Content="Xóa" Height="34" Padding="8,0" FontSize="11.5"/>
                  </Grid>
                </StackPanel>

                <StackPanel x:Name="StoreAppEnvKeyRow6" Margin="0,0,0,8" Visibility="Collapsed">
                  <TextBlock x:Name="StoreAppEnvSlotLabel6" Text="API Key 6" FontSize="11" Foreground="#64748B" Margin="0,0,0,3"/>
                  <Grid>
                    <Grid.ColumnDefinitions>
                      <ColumnDefinition Width="210"/>
                      <ColumnDefinition Width="10"/>
                      <ColumnDefinition Width="*"/>
                      <ColumnDefinition Width="8"/>
                      <ColumnDefinition Width="60"/>
                    </Grid.ColumnDefinitions>
                    <TextBox x:Name="StoreAppEnvKeyName6" Grid.Column="0" Style="{StaticResource ModernInput}" Height="34" ToolTip="Tên biến môi trường (VD: EXTERNAL_API_KEY_6)"/>
                    <Grid Grid.Column="2">
                      <PasswordBox x:Name="StoreAppEnvKeyPwd6" Style="{StaticResource ModernPassword}" Height="34"/>
                      <TextBox x:Name="StoreAppEnvKeyPlain6" Style="{StaticResource ModernInput}" Height="34" Visibility="Collapsed"/>
                    </Grid>
                    <Button x:Name="StoreAppEnvClearBtn6" Grid.Column="4" Style="{StaticResource SecondaryBtn}" Content="Xóa" Height="34" Padding="8,0" FontSize="11.5"/>
                  </Grid>
                </StackPanel>

                <Button x:Name="StoreAppEnvAddKeyBtn" Style="{StaticResource SoftAccentBtn}" Content="＋ Thêm ô API Key" Height="32" Padding="13,0" FontSize="12" HorizontalAlignment="Left" Margin="0,0,0,10"/>

                <Border x:Name="StoreAppEnvChannelWizardPanel" Background="#EFF6FF" BorderBrush="#BFDBFE" BorderThickness="1" CornerRadius="8" Padding="12,10" Margin="0,2,0,10" Visibility="Collapsed">
                  <StackPanel>
                    <TextBlock x:Name="StoreAppEnvChannelWizardTitle" Text="Kết nối Fanpage và Google Sheet &amp; YouTube" FontSize="12.5" FontWeight="SemiBold" Foreground="#1E3A8A"/>
                    <TextBlock x:Name="StoreAppEnvChannelWizardDesc" Text="Lưu các ô vừa điền, rồi đăng nhập và cấp quyền cho từng nền tảng. Em Trợ Lý tự lưu Fanpage, Sheet và kênh YouTube sau khi kết nối." FontSize="11.5" Foreground="#475569" TextWrapping="Wrap" Margin="0,3,0,6"/>
                    <TextBlock x:Name="StoreAppEnvSocialStatusText" FontSize="11.5" Foreground="#1E3A8A" TextWrapping="Wrap" Margin="0,0,0,8"/>
                    <WrapPanel>
                      <Button x:Name="StoreAppEnvChannelWizardBtn" Style="{StaticResource PrimaryBtn}" Content="Lưu và kết nối kênh" Height="36" Padding="16,0"/>
                      <Button x:Name="StoreAppEnvOpenSheetBtn" Style="{StaticResource SecondaryBtn}" Content="Mở Google Sheet duyệt bài" Height="36" Padding="12,0" Margin="8,0,0,0" Visibility="Collapsed"/>
                      <Button x:Name="StoreAppEnvOpenDashboardBtn" Style="{StaticResource SecondaryBtn}" Content="Mở Bảng điều khiển AI" Height="36" Padding="12,0" Margin="8,0,0,0" Visibility="Collapsed"/>
                    </WrapPanel>
                  </StackPanel>
                </Border>

                <Button x:Name="StoreAppEnvAdvancedBtn" Style="{StaticResource SecondaryBtn}" Content="▸ Mở rộng Base URL (tùy chọn)" Height="34" Padding="12,0" FontSize="12" HorizontalAlignment="Left" Margin="0,2,0,8"/>
                <StackPanel x:Name="StoreAppEnvAdvancedPanel" Visibility="Collapsed">
                  <TextBlock x:Name="StoreAppEnvAdvancedHint" Text="Có thể để trống các Base URL khi dùng địa chỉ API mặc định. Bấm ＋ nếu cần thêm nhiều Base URL." FontSize="11.5" Foreground="#475569" TextWrapping="Wrap" Margin="0,0,0,8"/>

                <Border Height="1" Background="#E2E8F0" Margin="0,2,0,10"/>

                <TextBlock Text="Base URL lưu dạng TEN_BASE_URL=url trong tệp .env:" FontSize="12" FontWeight="SemiBold" Foreground="#334155" Margin="0,0,0,8"/>

                <Grid Margin="0,0,0,4">
                  <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="210"/>
                    <ColumnDefinition Width="10"/>
                    <ColumnDefinition Width="*"/>
                    <ColumnDefinition Width="8"/>
                    <ColumnDefinition Width="60"/>
                  </Grid.ColumnDefinitions>
                  <TextBlock Grid.Column="0" Text="Tên Base URL (biến .env)" FontSize="11" FontWeight="SemiBold" Foreground="#64748B"/>
                  <TextBlock Grid.Column="2" Text="Địa chỉ Base URL (http:// hoặc https://)" FontSize="11" FontWeight="SemiBold" Foreground="#64748B"/>
                </Grid>

                <StackPanel x:Name="StoreAppEnvUrlRow1" Margin="0,0,0,8">
                  <TextBlock x:Name="StoreAppEnvUrlLabel1" Text="Base URL 1" FontSize="11" Foreground="#64748B" Margin="0,0,0,3"/>
                  <Grid>
                    <Grid.ColumnDefinitions>
                      <ColumnDefinition Width="210"/>
                      <ColumnDefinition Width="10"/>
                      <ColumnDefinition Width="*"/>
                      <ColumnDefinition Width="8"/>
                      <ColumnDefinition Width="60"/>
                    </Grid.ColumnDefinitions>
                    <TextBox x:Name="StoreAppEnvUrlName1" Grid.Column="0" Style="{StaticResource ModernInput}" Height="34" ToolTip="Tên biến Base URL trong .env (VD: OPENAI_BASE_URL)"/>
                    <TextBox x:Name="StoreAppEnvUrlVal1" Grid.Column="2" Style="{StaticResource ModernInput}" Height="34" ToolTip="Địa chỉ endpoint ngoài (VD: https://api.openai.com/v1)"/>
                    <Button x:Name="StoreAppEnvUrlClearBtn1" Grid.Column="4" Style="{StaticResource SecondaryBtn}" Content="Xóa" Height="34" Padding="8,0" FontSize="11.5"/>
                  </Grid>
                </StackPanel>

                <StackPanel x:Name="StoreAppEnvUrlRow2" Margin="0,0,0,8" Visibility="Collapsed">
                  <TextBlock x:Name="StoreAppEnvUrlLabel2" Text="Base URL 2" FontSize="11" Foreground="#64748B" Margin="0,0,0,3"/>
                  <Grid>
                    <Grid.ColumnDefinitions>
                      <ColumnDefinition Width="210"/>
                      <ColumnDefinition Width="10"/>
                      <ColumnDefinition Width="*"/>
                      <ColumnDefinition Width="8"/>
                      <ColumnDefinition Width="60"/>
                    </Grid.ColumnDefinitions>
                    <TextBox x:Name="StoreAppEnvUrlName2" Grid.Column="0" Style="{StaticResource ModernInput}" Height="34" ToolTip="Tên biến Base URL trong .env (VD: EXTERNAL_BASE_URL_2)"/>
                    <TextBox x:Name="StoreAppEnvUrlVal2" Grid.Column="2" Style="{StaticResource ModernInput}" Height="34" ToolTip="Địa chỉ endpoint ngoài (VD: https://example.com/v1)"/>
                    <Button x:Name="StoreAppEnvUrlClearBtn2" Grid.Column="4" Style="{StaticResource SecondaryBtn}" Content="Xóa" Height="34" Padding="8,0" FontSize="11.5"/>
                  </Grid>
                </StackPanel>

                <StackPanel x:Name="StoreAppEnvUrlRow3" Margin="0,0,0,6" Visibility="Collapsed">
                  <TextBlock x:Name="StoreAppEnvUrlLabel3" Text="Base URL 3" FontSize="11" Foreground="#64748B" Margin="0,0,0,3"/>
                  <Grid>
                    <Grid.ColumnDefinitions>
                      <ColumnDefinition Width="210"/>
                      <ColumnDefinition Width="10"/>
                      <ColumnDefinition Width="*"/>
                      <ColumnDefinition Width="8"/>
                      <ColumnDefinition Width="60"/>
                    </Grid.ColumnDefinitions>
                    <TextBox x:Name="StoreAppEnvUrlName3" Grid.Column="0" Style="{StaticResource ModernInput}" Height="34" ToolTip="Tên biến Base URL trong .env (VD: EXTERNAL_BASE_URL_3)"/>
                    <TextBox x:Name="StoreAppEnvUrlVal3" Grid.Column="2" Style="{StaticResource ModernInput}" Height="34" ToolTip="Địa chỉ endpoint ngoài (VD: http://127.0.0.1:5678)"/>
                    <Button x:Name="StoreAppEnvUrlClearBtn3" Grid.Column="4" Style="{StaticResource SecondaryBtn}" Content="Xóa" Height="34" Padding="8,0" FontSize="11.5"/>
                  </Grid>
                </StackPanel>

                <StackPanel x:Name="StoreAppEnvUrlRow4" Margin="0,0,0,8" Visibility="Collapsed">
                  <TextBlock x:Name="StoreAppEnvUrlLabel4" Text="Base URL 4" FontSize="11" Foreground="#64748B" Margin="0,0,0,3"/>
                  <Grid>
                    <Grid.ColumnDefinitions>
                      <ColumnDefinition Width="210"/>
                      <ColumnDefinition Width="10"/>
                      <ColumnDefinition Width="*"/>
                      <ColumnDefinition Width="8"/>
                      <ColumnDefinition Width="60"/>
                    </Grid.ColumnDefinitions>
                    <TextBox x:Name="StoreAppEnvUrlName4" Grid.Column="0" Style="{StaticResource ModernInput}" Height="34" ToolTip="Tên biến Base URL trong .env (VD: EXTERNAL_BASE_URL_4)"/>
                    <TextBox x:Name="StoreAppEnvUrlVal4" Grid.Column="2" Style="{StaticResource ModernInput}" Height="34" ToolTip="Địa chỉ endpoint ngoài (VD: https://example.com/v1)"/>
                    <Button x:Name="StoreAppEnvUrlClearBtn4" Grid.Column="4" Style="{StaticResource SecondaryBtn}" Content="Xóa" Height="34" Padding="8,0" FontSize="11.5"/>
                  </Grid>
                </StackPanel>
                <StackPanel x:Name="StoreAppEnvUrlRow5" Margin="0,0,0,8" Visibility="Collapsed">
                  <TextBlock x:Name="StoreAppEnvUrlLabel5" Text="Base URL 5" FontSize="11" Foreground="#64748B" Margin="0,0,0,3"/>
                  <Grid>
                    <Grid.ColumnDefinitions>
                      <ColumnDefinition Width="210"/>
                      <ColumnDefinition Width="10"/>
                      <ColumnDefinition Width="*"/>
                      <ColumnDefinition Width="8"/>
                      <ColumnDefinition Width="60"/>
                    </Grid.ColumnDefinitions>
                    <TextBox x:Name="StoreAppEnvUrlName5" Grid.Column="0" Style="{StaticResource ModernInput}" Height="34" ToolTip="Tên biến Base URL trong .env (VD: EXTERNAL_BASE_URL_5)"/>
                    <TextBox x:Name="StoreAppEnvUrlVal5" Grid.Column="2" Style="{StaticResource ModernInput}" Height="34" ToolTip="Địa chỉ endpoint ngoài (VD: https://example.com/v1)"/>
                    <Button x:Name="StoreAppEnvUrlClearBtn5" Grid.Column="4" Style="{StaticResource SecondaryBtn}" Content="Xóa" Height="34" Padding="8,0" FontSize="11.5"/>
                  </Grid>
                </StackPanel>
                <StackPanel x:Name="StoreAppEnvUrlRow6" Margin="0,0,0,6" Visibility="Collapsed">
                  <TextBlock x:Name="StoreAppEnvUrlLabel6" Text="Base URL 6" FontSize="11" Foreground="#64748B" Margin="0,0,0,3"/>
                  <Grid>
                    <Grid.ColumnDefinitions>
                      <ColumnDefinition Width="210"/>
                      <ColumnDefinition Width="10"/>
                      <ColumnDefinition Width="*"/>
                      <ColumnDefinition Width="8"/>
                      <ColumnDefinition Width="60"/>
                    </Grid.ColumnDefinitions>
                    <TextBox x:Name="StoreAppEnvUrlName6" Grid.Column="0" Style="{StaticResource ModernInput}" Height="34" ToolTip="Tên biến Base URL trong .env (VD: EXTERNAL_BASE_URL_6)"/>
                    <TextBox x:Name="StoreAppEnvUrlVal6" Grid.Column="2" Style="{StaticResource ModernInput}" Height="34" ToolTip="Địa chỉ endpoint ngoài (VD: https://example.com/v1)"/>
                    <Button x:Name="StoreAppEnvUrlClearBtn6" Grid.Column="4" Style="{StaticResource SecondaryBtn}" Content="Xóa" Height="34" Padding="8,0" FontSize="11.5"/>
                  </Grid>
                </StackPanel>

                <Button x:Name="StoreAppEnvAddUrlBtn" Style="{StaticResource SoftAccentBtn}" Content="＋ Thêm ô Base URL" Height="32" Padding="13,0" FontSize="12" HorizontalAlignment="Left" Margin="0,2,0,8"/>

                <TextBlock Style="{StaticResource FieldLabel}" Text="Tệp .env của ứng dụng trên máy" Margin="0,10,0,4"/>
                <Grid Margin="0,0,0,6">
                  <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="*"/>
                    <ColumnDefinition Width="8"/>
                    <ColumnDefinition Width="Auto"/>
                  </Grid.ColumnDefinitions>
                  <TextBox x:Name="StoreAppEnvPathBox" Grid.Column="0" Style="{StaticResource ModernInput}" Height="32" FontSize="11.5" Foreground="#475569" Background="#F8FAFC"/>
                  <Button x:Name="StoreAppEnvOpenFolderBtn" Grid.Column="2" Style="{StaticResource SecondaryBtn}" Content="Mở thư mục" Height="32" Padding="12,0" FontSize="11.5"/>
                </Grid>
                </StackPanel>

                <DockPanel Margin="0,10,0,0">
                  <Button x:Name="StoreAppEnvReloadBtn" DockPanel.Dock="Left" Style="{StaticResource SecondaryBtn}" Content="Tải lại từ .env" Height="34" Padding="12,0" FontSize="12"/>
                  <Button x:Name="StoreAppEnvSaveBtn" DockPanel.Dock="Right" Style="{StaticResource PrimaryBtn}" Content="Lưu &amp; Cập nhật (.env)" Height="36" Padding="18,0" FontSize="12.5"/>
                  <TextBlock Text="" VerticalAlignment="Center"/>
                </DockPanel>
              </StackPanel>
            </Border>

            <!-- Inline app configuration: each store module can own a panel like this. -->
            <Border x:Name="StoreAppConfigPanel" Style="{StaticResource CardBorder}" Padding="18,15" Margin="0,0,0,14" Visibility="Collapsed">
              <StackPanel>
                <DockPanel Margin="0,0,0,4">
                  <Button x:Name="StoreAppConfigCloseBtn" DockPanel.Dock="Right" Style="{StaticResource SecondaryBtn}" Content="Đóng" Height="32" Padding="12,0" FontSize="12"/>
                  <StackPanel>
                    <TextBlock x:Name="StoreAppConfigTitle" Text="Cài đặt ứng dụng" FontSize="15" FontWeight="Bold" Foreground="#0F172A"/>
                    <TextBlock x:Name="StoreAppConfigSubtitle" Text="Nhập thông số cần thiết rồi bấm cài đặt." FontSize="12" Foreground="#64748B" Margin="0,2,0,0" TextWrapping="Wrap"/>
                  </StackPanel>
                </DockPanel>
                <DockPanel Margin="0,8,0,4">
                  <Button x:Name="StoreVideoViewLogTopBtn" DockPanel.Dock="Right" Style="{StaticResource SecondaryBtn}" Content="Xem log" Height="26" Padding="10,0" FontSize="11.5" Margin="8,0,0,0" VerticalAlignment="Top" ToolTip="Xem nhật ký cài đặt chi tiết (đã ẩn thông tin nhạy cảm)"/>
                  <TextBlock x:Name="StoreAppConfigStatusText" Text="" FontSize="12" Foreground="#2563EB" VerticalAlignment="Center" TextWrapping="Wrap"/>
                </DockPanel>
                <ProgressBar x:Name="StoreAppConfigProgressBar" Style="{StaticResource ModernProgressBar}" Height="7" Minimum="0" Maximum="100" Value="0" Visibility="Collapsed" Margin="0,0,0,12"/>

                <Grid>
                  <Grid.ColumnDefinitions><ColumnDefinition Width="*"/><ColumnDefinition Width="12"/><ColumnDefinition Width="*"/></Grid.ColumnDefinitions>
                  <StackPanel Grid.Column="0">
                    <TextBlock Style="{StaticResource FieldLabel}" Text="Cách kết nối Bot Telegram"/>
                    <ComboBox x:Name="StoreVideoModeBox" Style="{StaticResource ModernComboBox}" SelectedIndex="0">
                      <ComboBoxItem Content="Mặc định dùng Bot Em Trợ Lý (hoặc tự động nếu bỏ trống Token)" Tag="existing_bot"/>
                      <ComboBoxItem Content="Dùng Bot Telegram riêng cho ứng dụng này" Tag="separate_bot"/>
                    </ComboBox>
                  </StackPanel>
                  <StackPanel Grid.Column="2">
                    <TextBlock x:Name="StoreVideoTokenLabel" Style="{StaticResource FieldLabel}" Text="Telegram Bot Token riêng (bỏ trống sẽ mặc định dùng Bot Em Trợ Lý)" TextWrapping="Wrap"/>
                    <PasswordBox x:Name="StoreVideoTokenBox" Style="{StaticResource ModernPassword}" IsEnabled="False" ToolTip="Nhập Token nếu muốn tạo Bot riêng cho ứng dụng video này; bỏ trống để mặc định dùng Bot của Em Trợ Lý"/>
                  </StackPanel>
                </Grid>
                <Grid Margin="0,10,0,0">
                  <Grid.ColumnDefinitions><ColumnDefinition Width="*"/><ColumnDefinition Width="12"/><ColumnDefinition Width="*"/></Grid.ColumnDefinitions>
                  <StackPanel Grid.Column="0">
                    <TextBlock Style="{StaticResource FieldLabel}" Text="Telegram Owner ID riêng (tùy chọn — bỏ trống dùng của Em Trợ Lý)" TextWrapping="Wrap"/>
                    <TextBox x:Name="StoreVideoOwnerBox" Style="{StaticResource ModernInput}" ToolTip="Nhập ID chủ sở hữu riêng (nhiều ID cách bởi dấu phẩy). Nếu bỏ trống cả Owner ID và Group ID sẽ mặc định dùng của Em Trợ Lý"/>
                  </StackPanel>
                  <StackPanel Grid.Column="2">
                    <TextBlock Style="{StaticResource FieldLabel}" Text="Telegram Group ID riêng (tùy chọn — thành viên trong nhóm toàn quyền)" TextWrapping="Wrap"/>
                    <TextBox x:Name="StoreVideoGroupBox" Style="{StaticResource ModernInput}" ToolTip="ID nhóm Telegram bắt đầu bằng dấu trừ (VD: -1001234567890). Mọi thành viên trong nhóm đều có toàn quyền không cần @mention; bỏ trống dùng mặc định của Em Trợ Lý"/>
                  </StackPanel>
                </Grid>
                <Grid Margin="0,10,0,0">
                  <Grid.ColumnDefinitions><ColumnDefinition Width="*"/><ColumnDefinition Width="12"/><ColumnDefinition Width="*"/></Grid.ColumnDefinitions>
                  <StackPanel Grid.Column="0">
                    <TextBlock x:Name="StoreVideoApiKeyLabel" Style="{StaticResource FieldLabel}" Text="Provider API Key (để trống dùng khóa đã xác minh hoặc khóa hiện có)" TextWrapping="Wrap"/>
                    <PasswordBox x:Name="StoreVideoApiKeyBox" Style="{StaticResource ModernPassword}" ToolTip="Có thể nhập lại để thay khóa đang dùng"/>
                  </StackPanel>
                  <StackPanel Grid.Column="2" VerticalAlignment="Bottom">
                    <CheckBox x:Name="StoreVideoCoreCheck" Content="Cài lõi Xưởng Video AI" IsChecked="True" IsEnabled="False" FontSize="12.5" FontWeight="SemiBold" Foreground="#0F172A"/>
                    <TextBlock Text="Bắt buộc để dùng tính năng sản xuất video." FontSize="11" Foreground="#64748B" Margin="0,4,0,0" TextWrapping="Wrap"/>
                  </StackPanel>
                </Grid>

                <Expander x:Name="StoreVideoChannelsExpander" Header="Kết nối Google Sheet, Facebook và YouTube (tùy chọn)" FontSize="12.5" FontWeight="SemiBold" Foreground="#475569" IsExpanded="False" Margin="0,14,0,0">
                  <StackPanel Margin="0,10,0,0">
                    <CheckBox x:Name="StoreVideoGoogleCheck" Content="Google Sheet / Drive" FontSize="12.5" FontWeight="SemiBold" Foreground="#0F172A"/>
                    <Grid Margin="0,7,0,0">
                      <Grid.ColumnDefinitions><ColumnDefinition Width="*"/><ColumnDefinition Width="12"/><ColumnDefinition Width="*"/></Grid.ColumnDefinitions>
                      <StackPanel Grid.Column="0"><TextBlock Style="{StaticResource FieldLabel}" Text="Link Google Sheet"/><TextBox x:Name="StoreVideoGoogleSheetBox" Style="{StaticResource ModernInput}"/></StackPanel>
                      <StackPanel Grid.Column="2">
                        <TextBlock Style="{StaticResource FieldLabel}" Text="Credentials JSON hoặc đường dẫn tệp"/>
                        <TextBox x:Name="StoreVideoGoogleCredBox" Style="{StaticResource ModernInput}" Height="62" ToolTip="Dán nội dung JSON hoặc nhập đường dẫn tệp JSON trên máy hiện tại"/>
                        <TextBlock Text="Có thể dán JSON nhiều dòng hoặc nhập đường dẫn tệp .json." FontSize="10.5" Foreground="#64748B" Margin="0,3,0,0" TextWrapping="Wrap"/>
                      </StackPanel>
                    </Grid>
                    <TextBlock Style="{StaticResource FieldLabel}" Text="Link thư mục Google Drive" Margin="0,8,0,4"/>
                    <TextBox x:Name="StoreVideoGoogleDriveBox" Style="{StaticResource ModernInput}"/>

                    <CheckBox x:Name="StoreVideoFacebookCheck" Content="Tự động đăng Facebook Fanpage" FontSize="12.5" FontWeight="SemiBold" Foreground="#0F172A" Margin="0,14,0,0"/>
                    <Grid Margin="0,7,0,0">
                      <Grid.ColumnDefinitions><ColumnDefinition Width="*"/><ColumnDefinition Width="12"/><ColumnDefinition Width="*"/></Grid.ColumnDefinitions>
                      <StackPanel Grid.Column="0"><TextBlock Style="{StaticResource FieldLabel}" Text="Facebook Page ID"/><TextBox x:Name="StoreVideoFacebookPageBox" Style="{StaticResource ModernInput}"/></StackPanel>
                      <StackPanel Grid.Column="2"><TextBlock Style="{StaticResource FieldLabel}" Text="Page Access Token (để trống để giữ token hiện có)" TextWrapping="Wrap"/><PasswordBox x:Name="StoreVideoFacebookTokenBox" Style="{StaticResource ModernPassword}" ToolTip="Để trống khi cập nhật để giữ token đã lưu"/></StackPanel>
                    </Grid>

                    <CheckBox x:Name="StoreVideoYoutubeCheck" Content="Tự động đăng YouTube Shorts / Video" FontSize="12.5" FontWeight="SemiBold" Foreground="#0F172A" Margin="0,14,0,0"/>
                    <Grid Margin="0,7,0,0">
                      <Grid.ColumnDefinitions><ColumnDefinition Width="*"/><ColumnDefinition Width="12"/><ColumnDefinition Width="*"/></Grid.ColumnDefinitions>
                      <StackPanel Grid.Column="0"><TextBlock Style="{StaticResource FieldLabel}" Text="Link kênh YouTube"/><TextBox x:Name="StoreVideoYoutubeChannelBox" Style="{StaticResource ModernInput}"/></StackPanel>
                      <StackPanel Grid.Column="2"><TextBlock Style="{StaticResource FieldLabel}" Text="YouTube Client ID"/><TextBox x:Name="StoreVideoYoutubeClientBox" Style="{StaticResource ModernInput}"/></StackPanel>
                    </Grid>
                    <TextBlock Style="{StaticResource FieldLabel}" Text="YouTube Client Secret (để trống để giữ secret hiện có)" Margin="0,8,0,4" TextWrapping="Wrap"/>
                    <PasswordBox x:Name="StoreVideoYoutubeSecretBox" Style="{StaticResource ModernPassword}" ToolTip="Để trống khi cập nhật để giữ secret đã lưu"/>
                  </StackPanel>
                </Expander>
                <DockPanel Margin="0,14,0,0">
                  <Button x:Name="StoreAppConfigInstallBtn" DockPanel.Dock="Right" Style="{StaticResource PrimaryBtn}" Content="Cài Xưởng Video AI" Height="38" Padding="18,0" FontSize="12.5"/>
                  <Button x:Name="StoreVideoEnvKeysBtn" DockPanel.Dock="Right" Style="{StaticResource SecondaryBtn}" Content="API Key &amp; URL (.env)" Height="38" Padding="14,0" FontSize="12" Margin="0,0,8,0"/>
                  <Button x:Name="StoreVideoViewLogBtn" DockPanel.Dock="Right" Style="{StaticResource SecondaryBtn}" Content="Xem log" Height="38" Padding="14,0" FontSize="12" Margin="0,0,8,0" ToolTip="Mở nhanh nhật ký cài đặt &amp; chẩn đoán lỗi Xưởng Video AI"/>
                  <Button x:Name="StoreVideoOpenStudioBtn" DockPanel.Dock="Right" Style="{StaticResource SoftAccentBtn}" Content="Mở Xưởng Video" Height="38" Padding="14,0" FontSize="12" Margin="0,0,8,0" Visibility="Collapsed"/>
                  <TextBlock Text="Thông tin nhạy cảm chỉ được truyền cho bộ cài cục bộ và không ghi vào catalog." FontSize="11" Foreground="#64748B" VerticalAlignment="Center" TextWrapping="Wrap"/>
                </DockPanel>
                <Border x:Name="StoreVideoLogPanel" Background="#0F172A" BorderBrush="#1E293B" BorderThickness="1" CornerRadius="10" Padding="12,10" Margin="0,12,0,0" Visibility="Collapsed">
                  <StackPanel>
                    <DockPanel Margin="0,0,0,8">
                      <StackPanel DockPanel.Dock="Right" Orientation="Horizontal">
                        <Button x:Name="StoreVideoCopyLogBtn" Style="{StaticResource SecondaryBtn}" Content="Sao chép log" Height="26" Padding="10,0" FontSize="11" Margin="0,0,6,0"/>
                        <Button x:Name="StoreVideoOpenLogFileBtn" Style="{StaticResource SecondaryBtn}" Content="Mở file .log" Height="26" Padding="10,0" FontSize="11" Margin="0,0,6,0"/>
                        <Button x:Name="StoreVideoHideLogBtn" Style="{StaticResource SecondaryBtn}" Content="Ẩn" Height="26" Padding="8,0" FontSize="11"/>
                      </StackPanel>
                      <TextBlock Text="Nhật ký cài đặt Xưởng Video AI (đã tự động ẩn Token &amp; API Key)" FontSize="11.5" FontWeight="SemiBold" Foreground="#E2E8F0" VerticalAlignment="Center" TextWrapping="Wrap"/>
                    </DockPanel>
                    <TextBox x:Name="StoreVideoLogBox" Height="185" TextWrapping="Wrap" FontSize="11.5" Background="#020617" Foreground="#E2E8F0" BorderBrush="#1E293B" BorderThickness="1" Padding="10,8"/>
                  </StackPanel>
                </Border>
              </StackPanel>
            </Border>

            <!-- Dynamic 2-Column App Store Cards -->
            <UniformGrid x:Name="StoreAppsGrid" Columns="2"/>
            <Border x:Name="StoreEmptyText" Style="{StaticResource CardBorder}" Padding="20,18" Visibility="Collapsed">
              <TextBlock Text="Không tìm thấy ứng dụng phù hợp với từ khóa hoặc bộ lọc đang chọn." FontSize="13" Foreground="#64748B" HorizontalAlignment="Center"/>
            </Border>
          </StackPanel>
        </ScrollViewer>

        <!-- VIEW F: LIVE ZALO QR LOGIN -->
        <ScrollViewer x:Name="ViewZaloQr" VerticalScrollBarVisibility="Auto" Padding="0,0,6,0" Visibility="Collapsed">
          <StackPanel>
            <Border Style="{StaticResource CardBorder}" Padding="26,24">
              <Grid>
                <Grid.ColumnDefinitions>
                  <ColumnDefinition Width="268"/>
                  <ColumnDefinition Width="26"/>
                  <ColumnDefinition Width="*"/>
                </Grid.ColumnDefinitions>

                <!-- Left QR / Connected Icon Frame -->
                <Border x:Name="ZaloQrFrame" Grid.Column="0" Width="264" Height="264" Background="#FFFFFF" BorderBrush="#BFDBFE" BorderThickness="1.5" CornerRadius="14" Padding="14" VerticalAlignment="Top">
                  <Grid>
                    <Image x:Name="ZaloQrImage" Width="232" Height="232" Stretch="Uniform" RenderOptions.BitmapScalingMode="NearestNeighbor" Visibility="Collapsed"/>
                    <StackPanel x:Name="ZaloQrLoadingBox" VerticalAlignment="Center" HorizontalAlignment="Center">
                      <TextBlock Text="Đang tạo mã QR..." FontSize="14.5" FontWeight="Bold" Foreground="#2563EB" HorizontalAlignment="Center"/>
                      <TextBlock Text="Vui lòng đợi ~3 giây" FontSize="12" Foreground="#64748B" HorizontalAlignment="Center" Margin="0,6,0,0"/>
                    </StackPanel>
                    <StackPanel x:Name="ZaloQrSuccessBox" VerticalAlignment="Center" HorizontalAlignment="Center" Visibility="Collapsed">
                      <Border Width="88" Height="88" CornerRadius="44" Background="#ECFDF5" BorderBrush="#6EE7B7" BorderThickness="2" HorizontalAlignment="Center" Margin="0,0,0,12">
                        <Border Width="64" Height="64" CornerRadius="32" Background="#10B981" HorizontalAlignment="Center" VerticalAlignment="Center">
                          <Path Data="M 18,33 L 28,43 L 46,22" Stroke="#FFFFFF" StrokeThickness="4.2" StrokeStartLineCap="Round" StrokeEndLineCap="Round" StrokeLineJoin="Round"/>
                        </Border>
                      </Border>
                      <TextBlock Text="Đã kết nối Zalo!" FontSize="16.5" FontWeight="Bold" Foreground="#065F46" HorizontalAlignment="Center"/>
                      <Border Background="#D1FAE5" BorderBrush="#6EE7B7" BorderThickness="1" CornerRadius="12" Padding="10,3" HorizontalAlignment="Center" Margin="0,8,0,0">
                        <StackPanel Orientation="Horizontal">
                          <Ellipse Width="7" Height="7" Fill="#059669" VerticalAlignment="Center" Margin="0,0,6,0"/>
                          <TextBlock Text="Đang trực tuyến" FontSize="11.5" FontWeight="Bold" Foreground="#065F46" VerticalAlignment="Center"/>
                        </StackPanel>
                      </Border>
                    </StackPanel>
                  </Grid>
                </Border>

                <!-- Right Instructions & Live Sync Status -->
                <StackPanel Grid.Column="2" VerticalAlignment="Center">
                  <DockPanel Margin="0,0,0,10">
                    <Border x:Name="ZaloQrTimerPill" DockPanel.Dock="Right" Background="#EFF6FF" BorderBrush="#BFDBFE" BorderThickness="1" CornerRadius="8" Padding="10,4" VerticalAlignment="Center">
                      <TextBlock x:Name="ZaloQrTimerText" Text="Đang chuẩn bị..." FontSize="12" FontWeight="Bold" Foreground="#1D4ED8"/>
                    </Border>
                    <TextBlock x:Name="ZaloQrMainHeading" Text="Quét mã QR đăng nhập Zalo" FontSize="17" FontWeight="Bold" Foreground="#0F172A" VerticalAlignment="Center"/>
                  </DockPanel>

                  <TextBlock x:Name="ZaloQrStatusText" Text="Đang khởi tạo phiên đăng nhập Zalo cá nhân..." FontSize="13.5" FontWeight="SemiBold" Foreground="#334155" TextWrapping="Wrap" Margin="0,0,0,10"/>

                  <Border x:Name="ZaloQrTgBanner" Background="#F8FAFC" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="8" Padding="12,9" Margin="0,0,0,12">
                    <TextBlock x:Name="ZaloQrTgText" Text="Chuẩn bị gửi đồng thời mã QR tới Telegram Chủ sở hữu..." FontSize="12.5" Foreground="#475569" TextWrapping="Wrap"/>
                  </Border>

                  <Border x:Name="ZaloQrGuideBox" Background="#F8FAFC" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="8" Padding="12,10" Margin="0,0,0,16">
                    <StackPanel>
                      <TextBlock Text="1. Mở ứng dụng Zalo trên điện thoại (hoặc xem ảnh gửi trong Telegram)." FontSize="12.5" Foreground="#334155" TextWrapping="Wrap" Margin="0,0,0,5"/>
                      <TextBlock Text="2. Bấm biểu tượng Quét mã QR ở góc trên bên phải ứng dụng Zalo." FontSize="12.5" Foreground="#334155" TextWrapping="Wrap" Margin="0,0,0,5"/>
                      <TextBlock Text="3. Quét mã bên trái và bấm Đăng nhập — phần mềm sẽ tự báo hoàn tất ngay!" FontSize="12.5" FontWeight="SemiBold" Foreground="#0F172A" TextWrapping="Wrap"/>
                    </StackPanel>
                  </Border>

                  <StackPanel Orientation="Horizontal">
                    <Button x:Name="ZaloQrRefreshBtn" Style="{StaticResource PrimaryBtn}" Content="Tạo mã QR mới" Margin="0,0,10,0"/>
                    <Button x:Name="ZaloQrBackBtn" Style="{StaticResource SecondaryBtn}" Content="Về Tổng quan"/>
                  </StackPanel>
                  <Button x:Name="ZaloSkillCatalogBtn" Style="{StaticResource SecondaryBtn}" Content="Kho skill Zalo" Margin="0,10,0,0" HorizontalAlignment="Left"/>
                </StackPanel>
              </Grid>
            </Border>
          </StackPanel>
        </ScrollViewer>

      </Grid>
    </DockPanel>

    <!-- FULL-WINDOW CUSTOMER LICENSE ACTIVATION GATE -->
    <Border x:Name="LicenseGateOverlay" Grid.Column="0" Grid.ColumnSpan="2" Panel.ZIndex="999" Background="#F1F5F9" Visibility="Visible">
      <Grid>
        <Border Width="520" VerticalAlignment="Center" HorizontalAlignment="Center" Style="{StaticResource CardBorder}" CornerRadius="16" Padding="34,30">
          <StackPanel>
            <Border Width="296" Background="#FFFFFF" BorderBrush="#CBD5E1" BorderThickness="1" CornerRadius="12" Padding="20,14" HorizontalAlignment="Center" Margin="0,0,0,16" SnapsToDevicePixels="True">
              <Border.Effect>
                <DropShadowEffect Color="#0F172A" BlurRadius="12" ShadowDepth="2" Direction="270" Opacity="0.05"/>
              </Border.Effect>
              <Image x:Name="LicenseLogoImage" Height="32" Stretch="Uniform" HorizontalAlignment="Center" VerticalAlignment="Center" SnapsToDevicePixels="True" RenderOptions.BitmapScalingMode="HighQuality"/>
            </Border>

            <Border Background="#EFF6FF" BorderBrush="#BFDBFE" BorderThickness="1" CornerRadius="14" Padding="12,4" HorizontalAlignment="Center" Margin="0,0,0,10">
              <StackPanel Orientation="Horizontal">
                <Border Width="16" Height="16" CornerRadius="8" Background="#2563EB" VerticalAlignment="Center" Margin="0,0,6,0">
                  <Path Data="M 3.5,8.2 L 6.6,11.2 L 12.6,5" Stroke="#FFFFFF" StrokeThickness="2" StrokeStartLineCap="Round" StrokeEndLineCap="Round" StrokeLineJoin="Round"/>
                </Border>
                <TextBlock Text="BẢO MẬT KHÁCH HÀNG CHÍNH THỨC" FontSize="11" FontWeight="Bold" Foreground="#1D4ED8" VerticalAlignment="Center"/>
              </StackPanel>
            </Border>

            <TextBlock Text="Kích hoạt Em Trợ Lý" FontSize="21" FontWeight="Bold" Foreground="#0F172A" HorizontalAlignment="Center"/>
            <TextBlock Text="Nhập Khóa kích hoạt (Provider API Key trên codex.anhlaptrinh.vn) — chỉ cần kích hoạt 1 lần duy nhất trên máy này, các lần sau mở thẳng phần mềm" FontSize="12.5" Foreground="#64748B" TextAlignment="Center" TextWrapping="Wrap" Margin="0,6,0,20"/>

            <StackPanel x:Name="LicenseCheckingBox" Visibility="Collapsed" Margin="0,6,0,12">
              <ProgressBar Style="{StaticResource ModernProgressBar}" Height="8" IsIndeterminate="True" Margin="0,0,0,10"/>
              <TextBlock Text="Đang xác thực bản quyền với máy chủ codex.anhlaptrinh.vn..." FontSize="13" FontWeight="SemiBold" Foreground="#1D4ED8" HorizontalAlignment="Center"/>
            </StackPanel>

            <StackPanel x:Name="LicenseInputBox" Visibility="Visible">
              <DockPanel Margin="0,0,0,6">
                <CheckBox x:Name="LicenseShowCheck" DockPanel.Dock="Right" Content="Hiện mã" FontSize="12" Foreground="#475569" VerticalAlignment="Center"/>
                <TextBlock Style="{StaticResource FieldLabel}" Text="Khóa kích hoạt / Provider API Key" Margin="0"/>
              </DockPanel>
              <Grid Margin="0,0,0,14">
                <PasswordBox x:Name="LicensePwdBox" Style="{StaticResource ModernPassword}" Height="40"/>
                <TextBox x:Name="LicensePlainBox" Style="{StaticResource ModernInput}" Height="40" Visibility="Collapsed"/>
              </Grid>

              <Border x:Name="LicenseMsgBanner" Background="#FEF2F2" BorderBrush="#FECACA" BorderThickness="1" CornerRadius="8" Padding="12,9" Margin="0,0,0,14" Visibility="Collapsed">
                <TextBlock x:Name="LicenseMsgText" Text="" FontSize="12.5" Foreground="#B91C1C" TextWrapping="Wrap"/>
              </Border>

              <Grid Margin="0,2,0,0">
                <Grid.ColumnDefinitions>
                  <ColumnDefinition Width="Auto"/>
                  <ColumnDefinition Width="10"/>
                  <ColumnDefinition Width="*"/>
                </Grid.ColumnDefinitions>
                <Button x:Name="LicenseExitBtn" Grid.Column="0" Style="{StaticResource SecondaryBtn}" Content="Thoát" MinWidth="108" Padding="16,0" Height="40"/>
                <Button x:Name="LicenseActivateBtn" Grid.Column="2" Style="{StaticResource PrimaryBtn}" Content="Kích hoạt &amp; Mở khóa phần mềm" Height="40"/>
              </Grid>
              <Button x:Name="LicenseSignOutBtn" Style="{StaticResource SoftDangerBtn}" Content="Thoát bản quyền hiện tại (bắt buộc nhập lại Token)" Height="36" Margin="0,10,0,0" Visibility="Collapsed"/>
              <Button x:Name="LicenseResetAllBtn" Style="{StaticResource SoftDangerBtn}" Content="↺  Reset cài lại từ đầu (xóa sạch dữ liệu cũ trên máy)" Height="36" Margin="0,8,0,0" Visibility="Collapsed"/>
            </StackPanel>

            <TextBlock Text="Chỉ khóa API hợp lệ do Anh Lập Trình cấp trên codex.anhlaptrinh.vn mới sử dụng được ứng dụng." FontSize="11.5" Foreground="#94A3B8" TextAlignment="Center" TextWrapping="Wrap" Margin="0,16,0,0"/>
          </StackPanel>
        </Border>
      </Grid>
    </Border>
  </Grid>
</Window>
'@

$xmlDoc = [xml]$xamlText
$reader = New-Object System.Xml.XmlNodeReader($xmlDoc)
try {
  $window = [System.Windows.Markup.XamlReader]::Load($reader)
} catch {
  $errMsg = if ($_.Exception.InnerException) { $_.Exception.InnerException.Message } else { $_.Exception.Message }
  if (-not $SmokeTest) {
    [void][System.Windows.Forms.MessageBox]::Show(
      "Không khởi tạo được giao diện Em Trợ Lý trên phiên bản Windows này:`r`n$errMsg",
      'Em Trợ Lý - Lỗi khởi động',
      [System.Windows.Forms.MessageBoxButtons]::OK,
      [System.Windows.Forms.MessageBoxIcon]::Error
    )
  }
  throw
}

function Get-Ui([string]$Name) {
  return $window.FindName($Name)
}

# WPF Adapters keeping 100% clean compatibility with installer contracts
function Enable-WpfCheckBoxAdapter($cb) {
  $cb | Add-Member -MemberType ScriptProperty -Name Checked -Value { [bool]$this.IsChecked } -SecondValue { param($v) $this.IsChecked = [bool]$v } -Force
  $cb | Add-Member -MemberType ScriptProperty -Name Enabled -Value { [bool]$this.IsEnabled } -SecondValue { param($v) $this.IsEnabled = [bool]$v } -Force
}

function New-WpfSecretBoxAdapter($pwdBox, $plainBox) {
  $state = [pscustomobject]@{
    PwdBox = $pwdBox
    PlainBox = $plainBox
    Masked = $true
  }
  $state | Add-Member -MemberType ScriptProperty -Name Text -Value {
    if ($this.Masked) { return [string]$this.PwdBox.Password }
    return [string]$this.PlainBox.Text
  } -SecondValue {
    param($v)
    $s = if ($null -eq $v) { '' } else { [string]$v }
    $this.PwdBox.Password = $s
    $this.PlainBox.Text = $s
  } -Force
  $state | Add-Member -MemberType ScriptProperty -Name UseSystemPasswordChar -Value {
    return [bool]$this.Masked
  } -SecondValue {
    param($v)
    $wantMask = [bool]$v
    if ($wantMask -and -not $this.Masked) {
      $this.PwdBox.Password = $this.PlainBox.Text
      $this.PlainBox.Visibility = [System.Windows.Visibility]::Collapsed
      $this.PwdBox.Visibility = [System.Windows.Visibility]::Visible
      $this.Masked = $true
    } elseif (-not $wantMask -and $this.Masked) {
      $this.PlainBox.Text = $this.PwdBox.Password
      $this.PwdBox.Visibility = [System.Windows.Visibility]::Collapsed
      $this.PlainBox.Visibility = [System.Windows.Visibility]::Visible
      $this.Masked = $false
    }
  } -Force
  $state | Add-Member -MemberType ScriptMethod -Name Clear -Value {
    $this.PwdBox.Clear()
    $this.PlainBox.Clear()
  } -Force
  return $state
}

# Bind Named Controls
$logoImage          = Get-Ui 'LogoImage'
$licenseLogoImage   = Get-Ui 'LicenseLogoImage'
$licenseGateOverlay = Get-Ui 'LicenseGateOverlay'
$licenseCheckingBox = Get-Ui 'LicenseCheckingBox'
$licenseInputBox    = Get-Ui 'LicenseInputBox'
$licenseShowCheck   = Get-Ui 'LicenseShowCheck'
$licensePwdBox      = Get-Ui 'LicensePwdBox'
$licensePlainBox    = Get-Ui 'LicensePlainBox'
$licenseKeyBox      = New-WpfSecretBoxAdapter $licensePwdBox $licensePlainBox
$licenseMsgBanner   = Get-Ui 'LicenseMsgBanner'
$licenseMsgText     = Get-Ui 'LicenseMsgText'
$licenseActivateBtn = Get-Ui 'LicenseActivateBtn'
$licenseExitBtn     = Get-Ui 'LicenseExitBtn'
$licenseSignOutBtn  = Get-Ui 'LicenseSignOutBtn'
$licenseResetAllBtn = Get-Ui 'LicenseResetAllBtn'
$sidebarLicensePill = Get-Ui 'SidebarLicensePill'
$sidebarSignOutLicenseBtn = Get-Ui 'SidebarSignOutLicenseBtn'
$sidebarZaloPill    = Get-Ui 'SidebarZaloPill'
$sidebarZaloIconCircle = Get-Ui 'SidebarZaloIconCircle'
$sidebarZaloCheckIcon = Get-Ui 'SidebarZaloCheckIcon'
$sidebarZaloPendingDot = Get-Ui 'SidebarZaloPendingDot'
$sidebarZaloText    = Get-Ui 'SidebarZaloText'
$sidebarStatusPill  = Get-Ui 'SidebarStatusPill'
$sidebarStatusDot   = Get-Ui 'SidebarStatusDot'
$sidebarStatusText  = Get-Ui 'SidebarStatusText'
$versionText        = Get-Ui 'VersionText'
$sidebarUpdateLinkBtn = Get-Ui 'SidebarUpdateLinkBtn'
$navHomeBtn         = Get-Ui 'NavHomeBtn'
$navHomeLabel       = Get-Ui 'NavHomeLabel'
$navModularBtn      = Get-Ui 'NavModularBtn'
$navStoreBtn        = Get-Ui 'NavStoreBtn'
$navSkillsBtn       = Get-Ui 'NavSkillsBtn'
$navConfigBtn       = Get-Ui 'NavConfigBtn'
$navConfigLabel     = Get-Ui 'NavConfigLabel'
$navCodexBtn        = Get-Ui 'NavCodexBtn'
$navDiagBtn         = Get-Ui 'NavDiagBtn'
$sidebarResetAllBtn = Get-Ui 'SidebarResetAllBtn'
$headerZaloBadge    = Get-Ui 'HeaderZaloBadge'
$headerAlreadyInstalledBtn = Get-Ui 'HeaderAlreadyInstalledBtn'
$headerUpdateBtn    = Get-Ui 'HeaderUpdateBtn'
$headerQuickBtn     = Get-Ui 'HeaderQuickBtn'
$headerTitle        = Get-Ui 'HeaderTitle'
$headerSubtitle     = Get-Ui 'HeaderSubtitle'
$appUpdateBanner    = Get-Ui 'AppUpdateBanner'
$appUpdateBadgeText = Get-Ui 'AppUpdateBadgeText'
$appUpdateTitleText = Get-Ui 'AppUpdateTitleText'
$appUpdateNotesBtn  = Get-Ui 'AppUpdateNotesBtn'
$appUpdateNowBtn    = Get-Ui 'AppUpdateNowBtn'
$appUpdateDismissBtn = Get-Ui 'AppUpdateDismissBtn'
$appUpdateProgressBar = Get-Ui 'AppUpdateProgressBar'
$stopTaskButton     = Get-Ui 'StopTaskBtn'
$cancelButton       = Get-Ui 'CancelBtn'
$primaryActionBtn   = Get-Ui 'PrimaryActionBtn'
$footerHintText     = Get-Ui 'FooterHintText'

$viewDashboard      = Get-Ui 'ViewDashboard'
$viewSetupForm      = Get-Ui 'ViewSetupForm'
$viewModular        = Get-Ui 'ViewModular'
$viewStore          = Get-Ui 'ViewStore'
$viewProgress       = Get-Ui 'ViewProgress'
$viewCodex          = Get-Ui 'ViewCodex'
$viewDiagnostics    = Get-Ui 'ViewDiagnostics'
$viewZaloQr         = Get-Ui 'ViewZaloQr'

$storeFilterPanel   = Get-Ui 'StoreFilterPanel'
$storeSearchBox     = Get-Ui 'StoreSearchBox'
$storeSearchPlaceholder = Get-Ui 'StoreSearchPlaceholder'
$storeSyncGitHubBtn = Get-Ui 'StoreSyncGitHubBtn'
$storeRefreshBtn    = Get-Ui 'StoreRefreshBtn'
$storeComboBanner   = Get-Ui 'StoreComboBanner'
$storeComboTitle    = Get-Ui 'StoreComboTitle'
$storeComboBadge    = Get-Ui 'StoreComboBadge'
$storeComboDesc     = Get-Ui 'StoreComboDesc'
$storeComboBtn      = Get-Ui 'StoreComboBtn'
$storeAppsGrid      = Get-Ui 'StoreAppsGrid'
$storeEmptyText     = Get-Ui 'StoreEmptyText'
$storeAppConfigPanel = Get-Ui 'StoreAppConfigPanel'
$storeAppConfigTitle = Get-Ui 'StoreAppConfigTitle'
$storeAppConfigSubtitle = Get-Ui 'StoreAppConfigSubtitle'
$storeAppConfigStatusText = Get-Ui 'StoreAppConfigStatusText'
$storeAppConfigProgressBar = Get-Ui 'StoreAppConfigProgressBar'
$storeAppConfigCloseBtn = Get-Ui 'StoreAppConfigCloseBtn'
$storeAppConfigInstallBtn = Get-Ui 'StoreAppConfigInstallBtn'
$storeVideoEnvKeysBtn = Get-Ui 'StoreVideoEnvKeysBtn'
$storeVideoViewLogBtn = Get-Ui 'StoreVideoViewLogBtn'
$storeVideoViewLogTopBtn = Get-Ui 'StoreVideoViewLogTopBtn'
$storeVideoLogPanel = Get-Ui 'StoreVideoLogPanel'
$storeVideoLogBox = Get-Ui 'StoreVideoLogBox'
if ($storeVideoLogBox) {
  $storeVideoLogBox.IsReadOnly = $true
  $storeVideoLogBox.AcceptsReturn = $true
  $storeVideoLogBox.VerticalScrollBarVisibility = [System.Windows.Controls.ScrollBarVisibility]::Auto
}
$storeVideoCopyLogBtn = Get-Ui 'StoreVideoCopyLogBtn'
$storeVideoOpenLogFileBtn = Get-Ui 'StoreVideoOpenLogFileBtn'
$storeVideoHideLogBtn = Get-Ui 'StoreVideoHideLogBtn'
$storeVideoOpenStudioBtn = Get-Ui 'StoreVideoOpenStudioBtn'
$storeAppEnvPanel = Get-Ui 'StoreAppEnvPanel'
$storeAppEnvChannelWizardPanel = Get-Ui 'StoreAppEnvChannelWizardPanel'
$storeAppEnvChannelWizardTitle = Get-Ui 'StoreAppEnvChannelWizardTitle'
$storeAppEnvChannelWizardDesc = Get-Ui 'StoreAppEnvChannelWizardDesc'
$storeAppEnvSocialStatusText = Get-Ui 'StoreAppEnvSocialStatusText'
$storeAppEnvOpenSheetBtn = Get-Ui 'StoreAppEnvOpenSheetBtn'
$storeAppEnvOpenDashboardBtn = Get-Ui 'StoreAppEnvOpenDashboardBtn'
$storeAppEnvAdvancedBtn = Get-Ui 'StoreAppEnvAdvancedBtn'
$storeAppEnvAdvancedPanel = Get-Ui 'StoreAppEnvAdvancedPanel'
$storeAppEnvAdvancedHint = Get-Ui 'StoreAppEnvAdvancedHint'
$storeAppEnvChannelWizardBtn = Get-Ui 'StoreAppEnvChannelWizardBtn'
$storeAppEnvTitle = Get-Ui 'StoreAppEnvTitle'
$storeAppEnvSubtitle = Get-Ui 'StoreAppEnvSubtitle'
$storeAppEnvKeySectionLabel = Get-Ui 'StoreAppEnvKeySectionLabel'
$storeAppEnvPathBox = Get-Ui 'StoreAppEnvPathBox'
if ($storeAppEnvPathBox) { $storeAppEnvPathBox.IsReadOnly = $true }
$storeAppEnvOpenFolderBtn = Get-Ui 'StoreAppEnvOpenFolderBtn'
$storeAppEnvStatusText = Get-Ui 'StoreAppEnvStatusText'
$storeAppEnvShowCheck = Get-Ui 'StoreAppEnvShowCheck'
$storeAppEnvCloseBtn = Get-Ui 'StoreAppEnvCloseBtn'
$storeAppEnvReloadBtn = Get-Ui 'StoreAppEnvReloadBtn'
$storeAppEnvSaveBtn = Get-Ui 'StoreAppEnvSaveBtn'
$storeAppEnvAddKeyBtn = Get-Ui 'StoreAppEnvAddKeyBtn'
$storeAppEnvAddUrlBtn = Get-Ui 'StoreAppEnvAddUrlBtn'
$storeAppEnvKeyRows = @((Get-Ui 'StoreAppEnvKeyRow1'), (Get-Ui 'StoreAppEnvKeyRow2'), (Get-Ui 'StoreAppEnvKeyRow3'), (Get-Ui 'StoreAppEnvKeyRow4'), (Get-Ui 'StoreAppEnvKeyRow5'), (Get-Ui 'StoreAppEnvKeyRow6'))
$storeAppEnvUrlRows = @((Get-Ui 'StoreAppEnvUrlRow1'), (Get-Ui 'StoreAppEnvUrlRow2'), (Get-Ui 'StoreAppEnvUrlRow3'), (Get-Ui 'StoreAppEnvUrlRow4'), (Get-Ui 'StoreAppEnvUrlRow5'), (Get-Ui 'StoreAppEnvUrlRow6'))
$script:storeEnvVisibleKeyCount = 1
$script:storeEnvVisibleUrlCount = 1
$storeAppEnvSlotLabels = @((Get-Ui 'StoreAppEnvSlotLabel1'), (Get-Ui 'StoreAppEnvSlotLabel2'), (Get-Ui 'StoreAppEnvSlotLabel3'), (Get-Ui 'StoreAppEnvSlotLabel4'), (Get-Ui 'StoreAppEnvSlotLabel5'), (Get-Ui 'StoreAppEnvSlotLabel6'))
$storeAppEnvKeyNames = @((Get-Ui 'StoreAppEnvKeyName1'), (Get-Ui 'StoreAppEnvKeyName2'), (Get-Ui 'StoreAppEnvKeyName3'), (Get-Ui 'StoreAppEnvKeyName4'), (Get-Ui 'StoreAppEnvKeyName5'), (Get-Ui 'StoreAppEnvKeyName6'))
$storeAppEnvKeyVals = @(
  (New-WpfSecretBoxAdapter (Get-Ui 'StoreAppEnvKeyPwd1') (Get-Ui 'StoreAppEnvKeyPlain1')),
  (New-WpfSecretBoxAdapter (Get-Ui 'StoreAppEnvKeyPwd2') (Get-Ui 'StoreAppEnvKeyPlain2')),
  (New-WpfSecretBoxAdapter (Get-Ui 'StoreAppEnvKeyPwd3') (Get-Ui 'StoreAppEnvKeyPlain3')),
  (New-WpfSecretBoxAdapter (Get-Ui 'StoreAppEnvKeyPwd4') (Get-Ui 'StoreAppEnvKeyPlain4')),
  (New-WpfSecretBoxAdapter (Get-Ui 'StoreAppEnvKeyPwd5') (Get-Ui 'StoreAppEnvKeyPlain5')),
  (New-WpfSecretBoxAdapter (Get-Ui 'StoreAppEnvKeyPwd6') (Get-Ui 'StoreAppEnvKeyPlain6'))
)
$storeAppEnvClearBtns = @((Get-Ui 'StoreAppEnvClearBtn1'), (Get-Ui 'StoreAppEnvClearBtn2'), (Get-Ui 'StoreAppEnvClearBtn3'), (Get-Ui 'StoreAppEnvClearBtn4'), (Get-Ui 'StoreAppEnvClearBtn5'), (Get-Ui 'StoreAppEnvClearBtn6'))
$storeAppEnvUrlLabels = @((Get-Ui 'StoreAppEnvUrlLabel1'), (Get-Ui 'StoreAppEnvUrlLabel2'), (Get-Ui 'StoreAppEnvUrlLabel3'), (Get-Ui 'StoreAppEnvUrlLabel4'), (Get-Ui 'StoreAppEnvUrlLabel5'), (Get-Ui 'StoreAppEnvUrlLabel6'))
$storeAppEnvUrlNames = @((Get-Ui 'StoreAppEnvUrlName1'), (Get-Ui 'StoreAppEnvUrlName2'), (Get-Ui 'StoreAppEnvUrlName3'), (Get-Ui 'StoreAppEnvUrlName4'), (Get-Ui 'StoreAppEnvUrlName5'), (Get-Ui 'StoreAppEnvUrlName6'))
$storeAppEnvUrlVals = @((Get-Ui 'StoreAppEnvUrlVal1'), (Get-Ui 'StoreAppEnvUrlVal2'), (Get-Ui 'StoreAppEnvUrlVal3'), (Get-Ui 'StoreAppEnvUrlVal4'), (Get-Ui 'StoreAppEnvUrlVal5'), (Get-Ui 'StoreAppEnvUrlVal6'))
$storeAppEnvUrlClearBtns = @((Get-Ui 'StoreAppEnvUrlClearBtn1'), (Get-Ui 'StoreAppEnvUrlClearBtn2'), (Get-Ui 'StoreAppEnvUrlClearBtn3'), (Get-Ui 'StoreAppEnvUrlClearBtn4'), (Get-Ui 'StoreAppEnvUrlClearBtn5'), (Get-Ui 'StoreAppEnvUrlClearBtn6'))
$storeVideoModeBox = Get-Ui 'StoreVideoModeBox'
$storeVideoTokenLabel = Get-Ui 'StoreVideoTokenLabel'
$storeVideoTokenBox = Get-Ui 'StoreVideoTokenBox'
$storeVideoOwnerBox = Get-Ui 'StoreVideoOwnerBox'
$storeVideoGroupBox = Get-Ui 'StoreVideoGroupBox'
$storeVideoApiKeyLabel = Get-Ui 'StoreVideoApiKeyLabel'
$storeVideoApiKeyBox = Get-Ui 'StoreVideoApiKeyBox'
$storeVideoCoreCheck = Get-Ui 'StoreVideoCoreCheck'
$storeVideoGoogleCheck = Get-Ui 'StoreVideoGoogleCheck'
$storeVideoGoogleSheetBox = Get-Ui 'StoreVideoGoogleSheetBox'
$storeVideoGoogleCredBox = Get-Ui 'StoreVideoGoogleCredBox'
$storeVideoGoogleDriveBox = Get-Ui 'StoreVideoGoogleDriveBox'
$storeVideoFacebookCheck = Get-Ui 'StoreVideoFacebookCheck'
$storeVideoFacebookPageBox = Get-Ui 'StoreVideoFacebookPageBox'
$storeVideoFacebookTokenBox = Get-Ui 'StoreVideoFacebookTokenBox'
$storeVideoYoutubeCheck = Get-Ui 'StoreVideoYoutubeCheck'
$storeVideoYoutubeChannelBox = Get-Ui 'StoreVideoYoutubeChannelBox'
$storeVideoYoutubeClientBox = Get-Ui 'StoreVideoYoutubeClientBox'
$storeVideoYoutubeSecretBox = Get-Ui 'StoreVideoYoutubeSecretBox'

$dashHeroTitle      = Get-Ui 'DashHeroTitle'
$dashHeroSub        = Get-Ui 'DashHeroSub'
$dashBackToSetupBtn = Get-Ui 'DashBackToSetupBtn'
$dashOpenWebBtn     = Get-Ui 'DashOpenWebBtn'
$dashRefreshBtn     = Get-Ui 'DashRefreshBtn'
$cardGwBadge        = Get-Ui 'CardGwBadge'
$cardGwBadgeText    = Get-Ui 'CardGwBadgeText'
$cardGwDot          = Get-Ui 'CardGwDot'
$cardGwStatus       = Get-Ui 'CardGwStatus'
$cardTgBadge        = Get-Ui 'CardTgBadge'
$cardTgBadgeText    = Get-Ui 'CardTgBadgeText'
$cardTgDot          = Get-Ui 'CardTgDot'
$cardTgStatus       = Get-Ui 'CardTgStatus'
$cardZaloBorder     = Get-Ui 'CardZaloBorder'
$cardZaloBadge      = Get-Ui 'CardZaloBadge'
$cardZaloBadgeIcon  = Get-Ui 'CardZaloBadgeIcon'
$cardZaloBadgeText  = Get-Ui 'CardZaloBadgeText'
$cardZaloDot        = Get-Ui 'CardZaloDot'
$cardZaloStatus     = Get-Ui 'CardZaloStatus'
$cardCodexBadge     = Get-Ui 'CardCodexBadge'
$cardCodexBadgeText = Get-Ui 'CardCodexBadgeText'
$cardCodexDot       = Get-Ui 'CardCodexDot'
$cardCodexStatus    = Get-Ui 'CardCodexStatus'
$dashRestartBtn     = Get-Ui 'DashRestartBtn'
$dashEditConfigBtn  = Get-Ui 'DashEditConfigBtn'
$dashZaloQrBtn      = Get-Ui 'DashZaloQrBtn'
$dashZaloBtn        = Get-Ui 'DashZaloBtn'
$dashCodexRepairBtn = Get-Ui 'DashCodexRepairBtn'
$dashOpenCodexBtn   = Get-Ui 'DashOpenCodexBtn'
$dashAutoHealBtn    = Get-Ui 'DashAutoHealBtn'
$dashExportBtn      = Get-Ui 'DashExportBtn'
$dashResetAllBtn    = Get-Ui 'DashResetAllBtn'

$manageEditBanner   = Get-Ui 'ManageEditBanner'
$savedDraftBanner   = Get-Ui 'SavedDraftBanner'
$savedDraftBannerText = Get-Ui 'SavedDraftBannerText'
$clearSavedDraftBtn = Get-Ui 'ClearSavedDraftBtn'
$setupComboCard     = Get-Ui 'SetupComboCard'
$comboFullOption    = Get-Ui 'ComboFullOption'
$comboDevOption     = Get-Ui 'ComboDevOption'
$comboInstalledOption = Get-Ui 'ComboInstalledOption'
$comboFullDot       = Get-Ui 'ComboFullDot'
$comboDevDot        = Get-Ui 'ComboDevDot'
$comboInstalledDot  = Get-Ui 'ComboInstalledDot'
$comboDevReadyBanner = Get-Ui 'ComboDevReadyBanner'
$setupTelegramCard  = Get-Ui 'SetupTelegramCard'
$setupLicenseAutoNote = Get-Ui 'SetupLicenseAutoNote'
$setupQuickChecksGrid = Get-Ui 'SetupQuickChecksGrid'
$setupZaloBox       = Get-Ui 'SetupZaloBox'
$setupExtraExpander = Get-Ui 'SetupExtraExpander'
$showSecretCheck    = Get-Ui 'ShowSecretCheck'
$tokenFieldLabel    = Get-Ui 'TokenFieldLabel'
$apiKeyFieldLabel   = Get-Ui 'ApiKeyFieldLabel'
$tokenPwdBox        = Get-Ui 'TokenPwdBox'
$tokenPlainBox      = Get-Ui 'TokenPlainBox'
$apiKeyPwdBox       = Get-Ui 'ApiKeyPwdBox'
$apiKeyPlainBox     = Get-Ui 'ApiKeyPlainBox'
$tokenBox           = New-WpfSecretBoxAdapter $tokenPwdBox $tokenPlainBox
$apiKeyBox          = New-WpfSecretBoxAdapter $apiKeyPwdBox $apiKeyPlainBox
$autoFetchIdBtn     = Get-Ui 'AutoFetchIdBtn'
$testConnBtn        = Get-Ui 'TestConnBtn'
$openTelegramWebBtn = Get-Ui 'OpenTelegramWebBtn'
$liveCheckBanner    = Get-Ui 'LiveCheckBanner'
$liveCheckText      = Get-Ui 'LiveCheckText'
$ownersBox          = Get-Ui 'OwnersBox'
$groupBox           = Get-Ui 'GroupBox'
$modelBox           = Get-Ui 'ModelBox'
$assistantBox       = Get-Ui 'AssistantBox'
$installOptionsCard = Get-Ui 'InstallOptionsCard'
$zaloCheck          = Get-Ui 'ZaloCheck'
$existingEditorCheck = Get-Ui 'ExistingEditorCheck'
$fullAccessCheck    = Get-Ui 'FullAccessCheck'
$advancedExpander   = Get-Ui 'AdvancedExpander'
$baseUrlBox         = Get-Ui 'BaseUrlBox'
$portBox            = Get-Ui 'PortBox'
$qrOwnerBox         = Get-Ui 'QrOwnerBox'
$audienceBox        = Get-Ui 'AudienceBox'
$addressingBox      = Get-Ui 'AddressingBox'
$styleBox           = Get-Ui 'StyleBox'

$coreReadyText      = Get-Ui 'CoreReadyText'
$progressCard       = Get-Ui 'ProgressCard'
$statusText         = Get-Ui 'StatusText'
$progressPercentText = Get-Ui 'ProgressPercentText'
$installProgressBar = Get-Ui 'InstallProgressBar'
$installChecklistCard = Get-Ui 'InstallChecklistCard'
$autoHealNoteBorder = Get-Ui 'AutoHealNoteBorder'
$autoHealProgressNote = Get-Ui 'AutoHealProgressNote'
$retryEditorPanel   = Get-Ui 'RetryEditorPanel'
$retryKeyPwdBox     = Get-Ui 'RetryKeyPwdBox'
$installFailureActions = Get-Ui 'InstallFailureActions'
$errorStepPill      = Get-Ui 'ErrorStepPill'
$errorStepText      = Get-Ui 'ErrorStepText'
$errorSummaryHeading = Get-Ui 'ErrorSummaryHeading'
$errorDetailBox     = Get-Ui 'ErrorDetailBox'
$btnCopyErrorDetail = Get-Ui 'BtnCopyErrorDetail'
$btnOpenCodexFromError = Get-Ui 'BtnOpenCodexFromError'
$btnBackToSetup     = Get-Ui 'BtnBackToSetup'
$btnInstallAutoHeal = Get-Ui 'BtnInstallAutoHeal'
$btnProgressExport  = Get-Ui 'BtnProgressExport'

$codexStateText     = Get-Ui 'CodexStateText'
$codexDirBox        = Get-Ui 'CodexDirBox'
$codexBrowseBtn     = Get-Ui 'CodexBrowseBtn'
$codexOpenDirBtn    = Get-Ui 'CodexOpenDirBtn'
$codexTerminalBtn   = Get-Ui 'CodexTerminalBtn'
$presetConfigBtn    = Get-Ui 'PresetConfigBtn'
$presetSkillBtn     = Get-Ui 'PresetSkillBtn'
$presetFixBtn       = Get-Ui 'PresetFixBtn'
$codexPromptBox     = Get-Ui 'CodexPromptBox'
$codexWriteCheck    = Get-Ui 'CodexWriteCheck'
$codexRunBtn        = Get-Ui 'CodexRunBtn'
$codexStopBtn       = Get-Ui 'CodexStopBtn'
$codexClearBtn      = Get-Ui 'CodexClearBtn'
$codexRefreshBtn    = Get-Ui 'CodexRefreshBtn'
$codexOutputBox     = Get-Ui 'CodexOutputBox'

# Apply TextBoxBase-inherited properties in code-behind for full Windows 10 (.NET 4.8.0) XamlReader compatibility
if ($baseUrlBox) {
  $baseUrlBox.IsReadOnly = $true
  $baseUrlBox.Background = (New-Object System.Windows.Media.BrushConverter).ConvertFromString('#F8FAFC')
  $baseUrlBox.Foreground = (New-Object System.Windows.Media.BrushConverter).ConvertFromString('#475569')
}
if ($errorDetailBox) {
  $errorDetailBox.IsReadOnly = $true
  $errorDetailBox.VerticalScrollBarVisibility = [System.Windows.Controls.ScrollBarVisibility]::Auto
}
if ($codexPromptBox) {
  $codexPromptBox.AcceptsReturn = $true
  $codexPromptBox.VerticalScrollBarVisibility = [System.Windows.Controls.ScrollBarVisibility]::Auto
}
if ($codexOutputBox) {
  $codexOutputBox.IsReadOnly = $true
  $codexOutputBox.VerticalScrollBarVisibility = [System.Windows.Controls.ScrollBarVisibility]::Auto
}
if ($storeVideoGoogleCredBox) {
  $storeVideoGoogleCredBox.AcceptsReturn = $true
  $storeVideoGoogleCredBox.TextWrapping = [System.Windows.TextWrapping]::Wrap
  $storeVideoGoogleCredBox.VerticalScrollBarVisibility = [System.Windows.Controls.ScrollBarVisibility]::Auto
}

$modProgressCard      = Get-Ui 'ModProgressCard'
$modActiveCompPill    = Get-Ui 'ModActiveCompPill'
$modActiveCompText    = Get-Ui 'ModActiveCompText'
$modProgressStatusText = Get-Ui 'ModProgressStatusText'
$modProgressPercentText = Get-Ui 'ModProgressPercentText'
$modProgressBar       = Get-Ui 'ModProgressBar'
$modProgressSubText   = Get-Ui 'ModProgressSubText'
$modFailureActions    = Get-Ui 'ModFailureActions'
$modErrorStepText     = Get-Ui 'ModErrorStepText'
$modErrorSummaryHeading = Get-Ui 'ModErrorSummaryHeading'
$modErrorDetailBox    = Get-Ui 'ModErrorDetailBox'
$modCopyErrorBtn      = Get-Ui 'ModCopyErrorBtn'
$modOpenCodexBtn      = Get-Ui 'ModOpenCodexBtn'
$modRetryBtn          = Get-Ui 'ModRetryBtn'
$modAutoHealBtn       = Get-Ui 'ModAutoHealBtn'
$modExportBtn         = Get-Ui 'ModExportBtn'
if ($modErrorDetailBox) {
  $modErrorDetailBox.IsReadOnly = $true
  $modErrorDetailBox.AcceptsReturn = $true
  $modErrorDetailBox.VerticalScrollBarVisibility = [System.Windows.Controls.ScrollBarVisibility]::Auto
}

$diagCheckUpdateBtn = Get-Ui 'DiagCheckUpdateBtn'
$diagUpdateStatusText = Get-Ui 'DiagUpdateStatusText'
$runPreflightBtn    = Get-Ui 'RunPreflightBtn'
$preflightListPanel = Get-Ui 'PreflightListPanel'
$diagAutoHealBtn    = Get-Ui 'DiagAutoHealBtn'
$diagRestartBtn     = Get-Ui 'DiagRestartBtn'
$diagZaloQrBtn      = Get-Ui 'DiagZaloQrBtn'
$diagZaloBtn        = Get-Ui 'DiagZaloBtn'
$diagCodexBtn       = Get-Ui 'DiagCodexBtn'
$diagUninstallBtn   = Get-Ui 'DiagUninstallBtn'
$diagExportBtn      = Get-Ui 'DiagExportBtn'
$diagShortcutBtn    = Get-Ui 'DiagShortcutBtn'
$diagChangeLicenseBtn = Get-Ui 'DiagChangeLicenseBtn'
$diagSignOutLicenseBtn = Get-Ui 'DiagSignOutLicenseBtn'
$diagResetAllBtn    = Get-Ui 'DiagResetAllBtn'

$modModelBox        = Get-Ui 'ModModelBox'
$modSelectAllBtn    = Get-Ui 'ModSelectAllBtn'
$modRefreshBtn      = Get-Ui 'ModRefreshBtn'
$modCheck1          = Get-Ui 'ModCheck1'
$modBadge1          = Get-Ui 'ModBadge1'
$modBadgeText1      = Get-Ui 'ModBadgeText1'
$modDetail1         = Get-Ui 'ModDetail1'
$modInstall1Btn     = Get-Ui 'ModInstall1Btn'
$modCheck2          = Get-Ui 'ModCheck2'
$modBadge2          = Get-Ui 'ModBadge2'
$modBadgeText2      = Get-Ui 'ModBadgeText2'
$modDetail2         = Get-Ui 'ModDetail2'
$modInstall2Btn     = Get-Ui 'ModInstall2Btn'
$modCheckAgyCli     = Get-Ui 'ModCheckAgyCli'
$modBadgeAgyCli     = Get-Ui 'ModBadgeAgyCli'
$modBadgeTextAgyCli = Get-Ui 'ModBadgeTextAgyCli'
$modDetailAgyCli    = Get-Ui 'ModDetailAgyCli'
$modInstallAgyCliBtn = Get-Ui 'ModInstallAgyCliBtn'
$modAgyCliCard      = Get-Ui 'ModAgyCliCard'
$modCheck3          = Get-Ui 'ModCheck3'
$modBadge3          = Get-Ui 'ModBadge3'
$modBadgeText3      = Get-Ui 'ModBadgeText3'
$modDetail3         = Get-Ui 'ModDetail3'
$modInstall3Btn     = Get-Ui 'ModInstall3Btn'
$modCheck4          = Get-Ui 'ModCheck4'
$modBadge4          = Get-Ui 'ModBadge4'
$modBadgeText4      = Get-Ui 'ModBadgeText4'
$modDetail4         = Get-Ui 'ModDetail4'
$modInstall4Btn     = Get-Ui 'ModInstall4Btn'
$modConfig4Btn      = Get-Ui 'ModConfig4Btn'
$modOpenClawInputsBox = Get-Ui 'ModOpenClawInputsBox'
$modZaloCheck       = Get-Ui 'ModZaloCheck'
$modTokenPwdBox     = Get-Ui 'ModTokenPwdBox'
$modAutoFetchBtn    = Get-Ui 'ModAutoFetchBtn'
$modOwnersBox       = Get-Ui 'ModOwnersBox'
$modGroupBox        = Get-Ui 'ModGroupBox'
$modTgStatusNote    = Get-Ui 'ModTgStatusNote'

$zaloQrFrame        = Get-Ui 'ZaloQrFrame'
$zaloQrImage        = Get-Ui 'ZaloQrImage'
$zaloQrLoadingBox   = Get-Ui 'ZaloQrLoadingBox'
$zaloQrSuccessBox   = Get-Ui 'ZaloQrSuccessBox'
$zaloQrMainHeading  = Get-Ui 'ZaloQrMainHeading'
$zaloQrTimerPill    = Get-Ui 'ZaloQrTimerPill'
$zaloQrTimerText    = Get-Ui 'ZaloQrTimerText'
$zaloQrStatusText   = Get-Ui 'ZaloQrStatusText'
$zaloQrTgBanner     = Get-Ui 'ZaloQrTgBanner'
$zaloQrTgText       = Get-Ui 'ZaloQrTgText'
$zaloQrGuideBox     = Get-Ui 'ZaloQrGuideBox'
$zaloQrRefreshBtn   = Get-Ui 'ZaloQrRefreshBtn'
$zaloQrBackBtn      = Get-Ui 'ZaloQrBackBtn'

Enable-WpfCheckBoxAdapter $zaloCheck
Enable-WpfCheckBoxAdapter $existingEditorCheck
Enable-WpfCheckBoxAdapter $fullAccessCheck

# Defaults matching installer contracts
$fullAccessCheck.Checked = $false
$zaloCheck.Checked = $true
$zaloCheck.Enabled = $true
$existingEditorCheck.Checked = $false
$versionText.Text = "v$($appVersionObj.InstallerVersion)"

foreach ($m in @('gpt-6.2-sol', 'GPT-6.1-terra', 'gpt-6.2-astra')) {
  [void]$modelBox.Items.Add($m)
  if ($modModelBox) { [void]$modModelBox.Items.Add($m) }
}
$modelBox.SelectedIndex = 0
if ($modModelBox) { $modModelBox.SelectedIndex = 0 }

# Load Brand Logo (alt.png — trimmed cleanly to crisp typography + dot-bar inside vector pill frame)
$logoPath = Join-Path $PayloadRoot 'alt.png'
if (-not (Test-Path -LiteralPath $logoPath -PathType Leaf) -and $PSScriptRoot) {
  $cand = Join-Path (Split-Path -Parent $PSScriptRoot) 'alt.png'
  if (Test-Path -LiteralPath $cand -PathType Leaf) { $logoPath = $cand }
}
if (Test-Path -LiteralPath $logoPath -PathType Leaf) {
  try {
    $imgBytes = [IO.File]::ReadAllBytes($logoPath)
    $ms = New-Object System.IO.MemoryStream(,$imgBytes)
    $bmp = New-Object System.Windows.Media.Imaging.BitmapImage
    $bmp.BeginInit()
    $bmp.CacheOption = [System.Windows.Media.Imaging.BitmapCacheOption]::OnLoad
    $bmp.DecodePixelWidth = 1085
    $bmp.StreamSource = $ms
    $bmp.EndInit()
    $bmp.Freeze()
    $ms.Dispose()

    $logoSourceFinal = $bmp
    if ($bmp.PixelWidth -ge 200 -and $bmp.PixelHeight -ge 70) {
      $cropX = [int][Math]::Round($bmp.PixelWidth * 0.046)
      $cropY = [int][Math]::Round($bmp.PixelHeight * 0.295)
      $cropW = [Math]::Max(100, [int][Math]::Round($bmp.PixelWidth * 0.908))
      $cropH = [Math]::Max(32, [int][Math]::Round($bmp.PixelHeight * 0.365))
      if (($cropX + $cropW) -gt $bmp.PixelWidth) { $cropW = $bmp.PixelWidth - $cropX }
      if (($cropY + $cropH) -gt $bmp.PixelHeight) { $cropH = $bmp.PixelHeight - $cropY }
      $cropped = New-Object System.Windows.Media.Imaging.CroppedBitmap($bmp, (New-Object System.Windows.Int32Rect($cropX, $cropY, $cropW, $cropH)))
      $cropped.Freeze()
      $logoSourceFinal = $cropped
    }

    $logoImage.Source = $logoSourceFinal
    if ($licenseLogoImage) { $licenseLogoImage.Source = $logoSourceFinal }
  } catch { }
}

$iconPath = Join-Path $PayloadRoot 'windows-installer\alt.ico'
if (-not (Test-Path -LiteralPath $iconPath -PathType Leaf) -and $PSScriptRoot) {
  $candIco = Join-Path $PSScriptRoot 'alt.ico'
  if (Test-Path -LiteralPath $candIco -PathType Leaf) { $iconPath = $candIco }
}
if (Test-Path -LiteralPath $iconPath -PathType Leaf) {
  try {
    $icoBytes = [IO.File]::ReadAllBytes($iconPath)
    $ims = New-Object System.IO.MemoryStream(,$icoBytes)
    $window.Icon = [System.Windows.Media.Imaging.BitmapFrame]::Create($ims, [System.Windows.Media.Imaging.BitmapCreateOptions]::None, [System.Windows.Media.Imaging.BitmapCacheOption]::OnLoad)
    $ims.Dispose()
  } catch { }
}

# State variables
$pending = Join-Path $env:USERPROFILE 'openclaw\installer-codex-pending.json'
$script:currentView = 'home'
$script:isManageMode = $false
$script:installRunning = $false
$script:installCompleted = $false
$script:retryEditor = $false
$script:currentManageAction = ''
$script:resultCode = 1
$script:runnerProcess = $null
$script:runnerDeadline = [datetime]::MinValue
$script:privateDir = $null
$script:secretFile = $null
$script:safeLog = $null
$script:sessionApiKeyFallback = ''
$script:lastInstallErrorDetail = ''
$script:lastFullErrorReport = ''
$script:lastActiveStepIndex = 1
$script:gatewayDashboardUrl = ''
$script:activeInstallOrigin = ''
$script:activeModularComponents = @()
$script:lastModularSelected = @()
$script:lastModularForceReinstall = $false

$script:codexProcess = $null
$script:codexPrivateDir = $null
$script:codexLogFile = $null
$script:codexLogOffset = 0
$script:codexRunning = $false

$script:zaloQrProcess = $null
$script:zaloQrDir = $null
$script:zaloQrStateFile = $null
$script:zaloQrPngFile = $null
$script:zaloQrLoadedTicks = 0
$script:zaloQrRunning = $false
$script:openZaloQrAfterManage = $false
$script:zaloConnectedState = $false
$script:zaloInstalledState = $false
$script:zaloSyncProc = $null
$script:lastZaloSyncAt = [datetime]::MinValue
$script:licenseVerified = $false
$script:licenseCheckRunning = $false
$script:licenseCanDismiss = $false
$script:draftHydrating = $false
$script:draftDirty = $false
$script:setupMode = 'full'
$script:storeCategory = 'all'
$script:storeCatalogCache = $null
$script:activeStoreCombo = $null
$script:detachedPayloadDir = $null
$script:latestUpdateInfo = $null
$script:appUpdateChecking = $false
$script:appUpdateInteractive = $false
$script:appUpdateDownloading = $false
$script:appUpdateStatusFile = ''
$script:relaunchingForUpdate = $false
$script:storeConfigApp = $null
$script:storeEnvApp = $null
$script:storeEnvLoadedNames = @()
$script:storeEnvLoadedUrlNames = @()
$script:storeInstallProcess = $null
$script:storeInstallConfigPath = ''
$script:storeInstallTimer = $null
$script:storeInstallOutputBuffer = ''
$script:storeInstallLastError = ''
$script:storeInstallResult = $null
$script:storeInstallStdoutTask = $null
$script:storeInstallStderrTask = $null
$script:storeInstallStdoutClosed = $false
$script:storeInstallStderrClosed = $false

$codexGuideText = "Hướng dẫn nhanh:`r`n1. Chọn thư mục cần chỉnh sửa (mặc định là thư mục Em Trợ Lý).`r`n2. Nhập yêu cầu bằng tiếng Việt vào ô phía trên (hoặc bấm 1 mẫu gợi ý).`r`n3. Bấm `"Thực hiện bằng Codex`" để Codex CLI tự đọc và sửa tệp giúp bạn."
$codexDirBox.Text = Get-CodexDefaultWorkspace
$codexOutputBox.Text = $codexGuideText

function New-Brush([string]$Hex) {
  return (New-Object System.Windows.Media.BrushConverter).ConvertFromString($Hex)
}

function Show-Error([string]$Message) {
  [void][System.Windows.MessageBox]::Show($window, $Message, 'Không thể tiếp tục', [System.Windows.MessageBoxButton]::OK, [System.Windows.MessageBoxImage]::Warning)
}

function Show-Info([string]$Message, [string]$Title = 'Thông báo') {
  [void][System.Windows.MessageBox]::Show($window, $Message, $Title, [System.Windows.MessageBoxButton]::OK, [System.Windows.MessageBoxImage]::Information)
}

function Cleanup-Secret {
  if ($script:privateDir -and (Test-Path -LiteralPath $script:privateDir)) {
    Remove-Item -LiteralPath $script:privateDir -Recurse -Force -ErrorAction SilentlyContinue
  }
}

function Cleanup-CodexRun {
  if ($script:codexPrivateDir -and (Test-Path -LiteralPath $script:codexPrivateDir)) {
    Remove-Item -LiteralPath $script:codexPrivateDir -Recurse -Force -ErrorAction SilentlyContinue
  }
  $script:codexPrivateDir = $null
  $script:codexLogFile = $null
  $script:codexLogOffset = 0
}

function Stop-ProcessTreeById([int]$ProcessId) {
  if ($ProcessId -le 0 -or $ProcessId -eq $PID) { return }
  try {
    $children = @(Get-CimInstance Win32_Process -Filter "ParentProcessId = $ProcessId" -ErrorAction SilentlyContinue)
    foreach ($child in $children) {
      if ($child.ProcessId) { Stop-ProcessTreeById ([int]$child.ProcessId) }
    }
  } catch { }
  try {
    $tkPath = Join-Path $env:SystemRoot 'System32\taskkill.exe'
    if (Test-Path -LiteralPath $tkPath -PathType Leaf) {
      $tkPsi = New-Object System.Diagnostics.ProcessStartInfo
      $tkPsi.FileName = $tkPath
      $tkPsi.Arguments = "/PID $ProcessId /T /F"
      $tkPsi.UseShellExecute = $false
      $tkPsi.CreateNoWindow = $true
      $tkPsi.RedirectStandardOutput = $true
      $tkPsi.RedirectStandardError = $true
      $tkProc = [Diagnostics.Process]::Start($tkPsi)
      [void]$tkProc.WaitForExit(3000)
      $tkProc.Dispose()
    }
  } catch { }
  try { Stop-Process -Id $ProcessId -Force -ErrorAction SilentlyContinue } catch { }
}

function Stop-CodexRun {
  if (-not $script:codexRunning) { return }
  if ($script:codexLogFile) {
    $pidPath = "$($script:codexLogFile).pid"
    if (Test-Path -LiteralPath $pidPath -PathType Leaf) {
      try {
        $childPid = ([IO.File]::ReadAllText($pidPath, [Text.Encoding]::ASCII)).Trim()
        if ($childPid -match '^[0-9]+$') { Stop-ProcessTreeById ([int]$childPid) }
      } catch { }
    }
  }
  if ($script:codexProcess) {
    try {
      if (-not $script:codexProcess.HasExited) {
        Stop-ProcessTreeById $script:codexProcess.Id
        try { $script:codexProcess.Kill() } catch { }
      }
    } catch { }
  }
}

# Async UI background task helper (keeps WPF silky-smooth during network checks)
$script:asyncTasks = New-Object System.Collections.ArrayList
$asyncTimer = New-Object System.Windows.Threading.DispatcherTimer
$asyncTimer.Interval = [TimeSpan]::FromMilliseconds(120)
$asyncTimer.Add_Tick({
  $nowUtc = [DateTime]::UtcNow
  for ($i = $script:asyncTasks.Count - 1; $i -ge 0; $i--) {
    $item = $script:asyncTasks[$i]
    $isTimedOut = (-not $item.Handle.IsCompleted) -and
      ($item.TimeoutMs -gt 0) -and
      (($nowUtc - $item.StartedAt).TotalMilliseconds -ge $item.TimeoutMs)
    if ($item.Handle.IsCompleted -or $isTimedOut) {
      $script:asyncTasks.RemoveAt($i)
      $res = $null
      $err = $null
      if ($isTimedOut) {
        $err = New-Object System.TimeoutException('Quá thời gian chờ phản hồi mạng.')
        $stalePs = $item.Ps
        [void][System.Threading.ThreadPool]::QueueUserWorkItem({
          param($p)
          try { $p.Stop() } catch { }
          try { $p.Dispose() } catch { }
        }, $stalePs)
      } else {
        try {
          $out = $item.Ps.EndInvoke($item.Handle)
          if ($out -and $out.Count -gt 0) { $res = $out[$out.Count - 1] }
        } catch {
          $err = $_
        } finally {
          try { $item.Ps.Dispose() } catch { }
        }
      }
      try {
        & $item.OnComplete $res $err
      } catch {
        if ($script:licenseCheckRunning) {
          $script:licenseCheckRunning = $false
          try { Show-LicenseGate ("Gặp sự cố khi mở khóa giao diện: " + $_.Exception.Message) } catch { }
        }
      }
    }
  }
  if ($script:asyncTasks.Count -eq 0) { $asyncTimer.Stop() }
})

function Start-AsyncUiTask {
  param(
    [Parameter(Mandatory=$true)][scriptblock]$Work,
    [hashtable]$Params = @{},
    [Parameter(Mandatory=$true)][scriptblock]$OnComplete,
    [int]$TimeoutMs = 25000
  )
  $ps = [PowerShell]::Create()
  [void]$ps.AddScript($Work.ToString())
  foreach ($k in $Params.Keys) {
    [void]$ps.AddParameter($k, $Params[$k])
  }
  $handle = $ps.BeginInvoke()
  [void]$script:asyncTasks.Add([pscustomobject]@{
    Ps         = $ps
    Handle     = $handle
    OnComplete = $OnComplete
    StartedAt  = [DateTime]::UtcNow
    TimeoutMs  = $TimeoutMs
  })
  if (-not $asyncTimer.IsEnabled) { $asyncTimer.Start() }
}

# 5-Step Progress Checklist Updater
function Set-ChecklistStep([int]$Index, [string]$State, [string]$Badge = '') {
  $iconCtrl = Get-Ui "Step${Index}Icon"
  $textCtrl = Get-Ui "Step${Index}Text"
  $badgeCtrl = Get-Ui "Step${Index}Badge"
  if (-not $iconCtrl) { return }
  switch ($State) {
    'done' {
      $iconCtrl.Text = '✓'
      $iconCtrl.Foreground = New-Brush '#059669'
      $textCtrl.Foreground = New-Brush '#0F172A'
      $textCtrl.FontWeight = [System.Windows.FontWeights]::SemiBold
      $badgeCtrl.Text = if ($Badge) { $Badge } else { 'Hoàn tất' }
      $badgeCtrl.Foreground = New-Brush '#059669'
    }
    'active' {
      $iconCtrl.Text = '●'
      $iconCtrl.Foreground = New-Brush '#2563EB'
      $textCtrl.Foreground = New-Brush '#1D4ED8'
      $textCtrl.FontWeight = [System.Windows.FontWeights]::Bold
      $badgeCtrl.Text = if ($Badge) { $Badge } else { 'Đang chạy...' }
      $badgeCtrl.Foreground = New-Brush '#2563EB'
    }
    'heal' {
      $iconCtrl.Text = '↻'
      $iconCtrl.Foreground = New-Brush '#D97706'
      $textCtrl.Foreground = New-Brush '#B45309'
      $textCtrl.FontWeight = [System.Windows.FontWeights]::Bold
      $badgeCtrl.Text = if ($Badge) { $Badge } else { 'Codex đang tự sửa...' }
      $badgeCtrl.Foreground = New-Brush '#D97706'
    }
    'skipped' {
      $iconCtrl.Text = '—'
      $iconCtrl.Foreground = New-Brush '#94A3B8'
      $textCtrl.Foreground = New-Brush '#94A3B8'
      $textCtrl.FontWeight = [System.Windows.FontWeights]::Normal
      $badgeCtrl.Text = 'Bỏ qua'
      $badgeCtrl.Foreground = New-Brush '#94A3B8'
    }
    'error' {
      $iconCtrl.Text = '✕'
      $iconCtrl.Foreground = New-Brush '#DC2626'
      $textCtrl.Foreground = New-Brush '#DC2626'
      $textCtrl.FontWeight = [System.Windows.FontWeights]::Bold
      $badgeCtrl.Text = if ($Badge) { $Badge } else { 'Gặp lỗi' }
      $badgeCtrl.Foreground = New-Brush '#DC2626'
    }
    default {
      $iconCtrl.Text = '○'
      $iconCtrl.Foreground = New-Brush '#94A3B8'
      $textCtrl.Foreground = New-Brush '#475569'
      $textCtrl.FontWeight = [System.Windows.FontWeights]::Normal
      $badgeCtrl.Text = 'Chờ thực hiện'
      $badgeCtrl.Foreground = New-Brush '#94A3B8'
    }
  }
}

function Update-ProgressFromStatus([string]$Message) {
  $zaloOn = $zaloCheck.Checked
  $editorOn = (-not $existingEditorCheck.Checked)
  $pct = 8
  $activeStep = 1
  $isHealing = ($Message -match 'Codex CLI đang tự động|Codex CLI đã xử lý|Phát hiện sự cố|tự sửa lỗi')

  if ($Message.StartsWith('Hoàn tất:')) {
    $pct = 100
    for ($s = 1; $s -le 5; $s++) {
      if ($s -eq 5 -and -not $zaloOn) { Set-ChecklistStep 5 'skipped' }
      elseif ($s -eq 2 -and -not $editorOn) { Set-ChecklistStep 2 'done' 'Đã cài Codex CLI' }
      else { Set-ChecklistStep $s 'done' }
    }
    $installProgressBar.IsIndeterminate = $false
    $installProgressBar.Value = 100
    $progressPercentText.Text = '100%'
    return
  }

  $activeBadge = ''
  $subPct = -1
  if ($Message -match '(?<!\d)(\d{1,3})%') {
    $subPct = [Math]::Max(0, [Math]::Min(100, [int]$Matches[1]))
  }

  if ($isHealing) {
    $activeStep = [Math]::Max(1, [Math]::Min(5, [int]$script:lastActiveStepIndex))
    $pct = [Math]::Max(20, [int]$installProgressBar.Value)
  } elseif ($Message -match 'Zalo|/zaloqr|menu Telegram') {
    $activeStep = 5
    $pct = 90
  } elseif ($Message -match 'OpenClaw|kỹ năng|Full Exec|Gateway|lệnh openclaw') {
    $activeStep = 4
    $pct = 74
  } elseif ($Message -match 'Node\.js|Python|FFmpeg|môi trường|gói môi trường|tải song song|NuGet') {
    $activeStep = 3
    $pct = if ($subPct -ge 0) { 46 + [int][Math]::Round($subPct * 0.16) } else { 54 }
    if ($subPct -ge 0) {
      $activeBadge = "Đang tải $subPct%"
    } elseif ($Message -match 'cài đặt|giải nén|xác thực') {
      $activeBadge = 'Đang cài đặt...'
    } else {
      $activeBadge = 'Đang kiểm tra...'
    }
  } elseif ($Message -match 'Antigravity|Codex Extension|gói Codex CLI|giải nén và kích hoạt Codex|khóa API cho Codex|cài Codex|kiểm tra Codex|Codex CLI|lối tắt|Thử lại bước Codex') {
    $activeStep = 2
    $pct = if ($subPct -ge 0) { 20 + [int][Math]::Round($subPct * 0.22) } else { 30 }
    if ($subPct -ge 0) { $activeBadge = "Đang tải $subPct%" }
  } elseif ($Message -match 'kiểm tra API|bot Telegram|máy chủ AI|đầu vào|bắt đầu|thông tin') {
    $activeStep = 1
    $pct = 12
  } else {
    $activeStep = [Math]::Max(1, [Math]::Min(5, [int]$script:lastActiveStepIndex))
    $pct = [Math]::Max(12, [int]$installProgressBar.Value)
  }
  $script:lastActiveStepIndex = $activeStep

  if ($script:currentManageAction) {
    $installProgressBar.IsIndeterminate = $true
    $progressPercentText.Text = 'Đang xử lý...'
    return
  }

  $installProgressBar.IsIndeterminate = $false
  $installProgressBar.Value = $pct
  $progressPercentText.Text = "$pct%"

  for ($s = 1; $s -le 5; $s++) {
    if ($s -eq 5 -and -not $zaloOn) { Set-ChecklistStep 5 'skipped'; continue }
    if ($s -lt $activeStep) {
      if ($s -eq 2 -and -not $editorOn) { Set-ChecklistStep 2 'done' 'Đã cài Codex CLI' }
      else { Set-ChecklistStep $s 'done' }
    } elseif ($s -eq $activeStep) {
      if ($isHealing) { Set-ChecklistStep $s 'heal' }
      else { Set-ChecklistStep $s 'active' $activeBadge }
    } else {
      Set-ChecklistStep $s 'pending'
    }
  }
}

function Update-CodexAvailability {
  $info = Find-EmTroLyCodexCli
  $codexStateText.Text = $info.Label
  $codexStateText.Foreground = if ($info.Available) { New-Brush '#059669' } else { New-Brush '#D97706' }
  $codexRunBtn.IsEnabled = (-not $script:codexRunning -and $info.Available)
  $codexStopBtn.IsEnabled = $script:codexRunning
  $codexTerminalBtn.IsEnabled = (-not $script:codexRunning -and $info.Available)
  return $info
}

function Update-ZaloGlobalBadges {
  if ($script:isManageMode -and $script:zaloInstalledState) {
    $sidebarZaloPill.Visibility = [System.Windows.Visibility]::Visible
    if ($script:zaloConnectedState) {
      $sidebarZaloPill.Background = New-Brush '#ECFDF5'
      $sidebarZaloPill.BorderBrush = New-Brush '#6EE7B7'
      $sidebarZaloIconCircle.Background = New-Brush '#10B981'
      $sidebarZaloCheckIcon.Visibility = [System.Windows.Visibility]::Visible
      $sidebarZaloPendingDot.Visibility = [System.Windows.Visibility]::Collapsed
      $sidebarZaloText.Text = 'Zalo: Đã kết nối'
      $sidebarZaloText.Foreground = New-Brush '#065F46'
      $headerZaloBadge.Visibility = [System.Windows.Visibility]::Visible
    } else {
      $sidebarZaloPill.Background = New-Brush '#FFFBEB'
      $sidebarZaloPill.BorderBrush = New-Brush '#FDE68A'
      $sidebarZaloIconCircle.Background = New-Brush '#F59E0B'
      $sidebarZaloCheckIcon.Visibility = [System.Windows.Visibility]::Collapsed
      $sidebarZaloPendingDot.Visibility = [System.Windows.Visibility]::Visible
      $sidebarZaloText.Text = 'Zalo: Chưa kết nối'
      $sidebarZaloText.Foreground = New-Brush '#B45309'
      $headerZaloBadge.Visibility = [System.Windows.Visibility]::Collapsed
    }
  } else {
    $sidebarZaloPill.Visibility = [System.Windows.Visibility]::Collapsed
    $headerZaloBadge.Visibility = [System.Windows.Visibility]::Collapsed
  }
}

function Start-LiveZaloStatusSync([switch]$Force) {
  if ($SmokeTest -or -not $script:isManageMode) { return }
  if ($script:zaloSyncProc -and -not $script:zaloSyncProc.HasExited) { return }
  if (-not $Force -and $script:lastZaloSyncAt -gt (Get-Date).AddSeconds(-12)) { return }
  $st = Get-EmTroLyInstalledState
  if (-not $st.OpenClawInstalled -or -not $st.ZaloInstalled) { return }
  $bridgeScript = Resolve-HelperScript 'zalo-qr-session.mjs'
  $nodeExe = Resolve-EmTroLyNodeBinary -OpenClawRoot $st.Root
  if (-not (Test-Path -LiteralPath $bridgeScript -PathType Leaf) -or -not $nodeExe) { return }
  try {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $nodeExe
    $psi.Arguments = '"' + $bridgeScript.Replace('"', '\"') + '" --sync-status --root "' + $st.Root.Replace('"', '\"') + '"'
    $psi.WorkingDirectory = $st.Root
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $script:zaloSyncProc = [Diagnostics.Process]::Start($psi)
    $script:lastZaloSyncAt = Get-Date
    if (-not $liveSyncTimer.IsEnabled) { $liveSyncTimer.Start() }
  } catch { }
}

function Update-DashboardCards {
  if (-not $script:isManageMode) { return }
  $dash = if (Get-Command Get-EmTroLyLiveDashboardStatus -ErrorAction SilentlyContinue) {
    Get-EmTroLyLiveDashboardStatus
  } else { $null }
  if (-not $dash -or -not $dash.State) { return }
  $st = $dash.State
  $script:gatewayDashboardUrl = $dash.GatewayUrl
  $script:zaloInstalledState = [bool]$st.ZaloInstalled

  $dashHeroTitle.Text = "$($st.AssistantName) đã sẵn sàng trên máy"
  $isAssumedOnly = ($st.PSObject.Properties['AssumedInstalled'] -and [bool]$st.AssumedInstalled) -and (-not ($st.PSObject.Properties['HasNativeConfig'] -and [bool]$st.HasNativeConfig))
  $hasAnyLocalCfg = (-not $st.PSObject.Properties['HasLocalConfig']) -or [bool]$st.HasLocalConfig
  if ($dashBackToSetupBtn) {
    $dashBackToSetupBtn.Visibility = if ($isAssumedOnly) { [System.Windows.Visibility]::Visible } else { [System.Windows.Visibility]::Collapsed }
  }
  if ($isAssumedOnly -and -not $hasAnyLocalCfg) {
    $dashHeroSub.Text = "Chế độ: Đã Cài Em Trợ Lý (bản cài sẵn trên máy) · Model: $($st.Model)"
  } else {
    $grpHeroDisplay = if ([string]::IsNullOrWhiteSpace($st.GroupId)) { 'Không gắn nhóm (chỉ DM)' } else { $st.GroupId }
    $ownerHeroDisplay = if ([string]::IsNullOrWhiteSpace($st.OwnerIds)) { 'Chưa gắn Telegram (tùy chọn)' } else { $st.OwnerIds }
    $dashHeroSub.Text = "Model: $($st.Model) · Gateway Token: emtroly · Owner IDs: $ownerHeroDisplay · Group: $grpHeroDisplay"
  }
  $dashOpenWebBtn.IsEnabled = (-not [string]::IsNullOrWhiteSpace($dash.GatewayUrl))

  if ($dash.PSObject.Properties['OpenClawNeedsUpgrade'] -and $dash.OpenClawNeedsUpgrade) {
    $cardGwDot.Fill = New-Brush '#2563EB'
    $cardGwBadge.Background = New-Brush '#EFF6FF'
    $cardGwBadge.BorderBrush = New-Brush '#BFDBFE'
    $cardGwBadgeText.Foreground = New-Brush '#1D4ED8'
    $cardGwBadgeText.Text = "↑ Có bản mới v$($dash.OpenClawTargetVersion)"
    $cardGwStatus.Text = "Đang dùng v$($dash.OpenClawInstalledVersion) · Có thể nâng cấp lên v$($dash.OpenClawTargetVersion) (giữ nguyên toàn bộ dữ liệu)."
    $dashRestartBtn.Content = "Nâng cấp OpenClaw v$($dash.OpenClawTargetVersion)"
  } elseif ($dash.GatewayOnline) {
    $cardGwDot.Fill = New-Brush '#059669'
    $cardGwBadge.Background = New-Brush '#ECFDF5'
    $cardGwBadge.BorderBrush = New-Brush '#A7F3D0'
    $cardGwBadgeText.Foreground = New-Brush '#065F46'
    $cardGwBadgeText.Text = '✓ Đang kết nối'
    $cardGwStatus.Text = "Đang hoạt động tốt tại cổng $($dash.GatewayPort) (127.0.0.1:$($dash.GatewayPort) · Token: emtroly)"
    $dashRestartBtn.Content = 'Kiểm tra & Khởi động lại'
  } elseif ($isAssumedOnly) {
    $cardGwDot.Fill = New-Brush '#059669'
    $cardGwBadge.Background = New-Brush '#ECFDF5'
    $cardGwBadge.BorderBrush = New-Brush '#A7F3D0'
    $cardGwBadgeText.Foreground = New-Brush '#065F46'
    $cardGwBadgeText.Text = '✓ Đã cài sẵn'
    $cardGwStatus.Text = 'Đang dùng bản Em Trợ Lý đã cài sẵn trên máy · Bấm "← Cài đặt mới" ở góc trên nếu muốn cài mới trọn gói.'
    $dashRestartBtn.Content = 'Kiểm tra & Khởi động lại'
  } else {
    $cardGwDot.Fill = New-Brush '#D97706'
    $cardGwBadge.Background = New-Brush '#FFFBEB'
    $cardGwBadge.BorderBrush = New-Brush '#FDE68A'
    $cardGwBadgeText.Foreground = New-Brush '#B45309'
    $cardGwBadgeText.Text = '● Chưa phản hồi'
    $cardGwStatus.Text = "Cổng $($st.GatewayPort) chưa phản hồi — bấm Khởi động lại hoặc Tự sửa lỗi bằng Codex."
    $dashRestartBtn.Content = 'Kiểm tra & Khởi động lại'
  }

  if ($st.HasTelegramToken) {
    $cardTgDot.Fill = New-Brush '#059669'
    $cardTgBadge.Background = New-Brush '#ECFDF5'
    $cardTgBadge.BorderBrush = New-Brush '#A7F3D0'
    $cardTgBadgeText.Foreground = New-Brush '#065F46'
    $cardTgBadgeText.Text = '✓ Đã kết nối'
    $cardTgStatus.Text = "Đã lưu Bot Token an toàn · $($dash.OwnerCount) Owner được cấp quyền Full Exec."
  } elseif ($isAssumedOnly) {
    $cardTgDot.Fill = New-Brush '#059669'
    $cardTgBadge.Background = New-Brush '#ECFDF5'
    $cardTgBadge.BorderBrush = New-Brush '#A7F3D0'
    $cardTgBadgeText.Foreground = New-Brush '#065F46'
    $cardTgBadgeText.Text = '✓ Đã cài sẵn'
    $cardTgStatus.Text = 'Đang sử dụng kết nối Bot Telegram theo bản Em Trợ Lý đã cài sẵn trên máy.'
  } else {
    $cardTgDot.Fill = New-Brush '#94A3B8'
    $cardTgBadge.Background = New-Brush '#F1F5F9'
    $cardTgBadge.BorderBrush = New-Brush '#E2E8F0'
    $cardTgBadgeText.Foreground = New-Brush '#64748B'
    $cardTgBadgeText.Text = '○ Chưa gắn (Tùy chọn)'
    $cardTgStatus.Text = 'Chưa gắn Bot Telegram (không bắt buộc) · Đang dùng qua Dashboard Web (Token: emtroly) / Zalo. Bấm bên dưới để thêm Bot khi cần.'
  }

  $isZaloLinked = ($st.ZaloInstalled -and $dash.PSObject.Properties['ZaloLinked'] -and $dash.ZaloLinked)
  $script:zaloConnectedState = [bool]$isZaloLinked

  if ($st.ZaloInstalled) {
    if ($isZaloLinked) {
      $cardZaloDot.Fill = New-Brush '#059669'
      $cardZaloBorder.BorderBrush = New-Brush '#A7F3D0'
      $cardZaloBadge.Background = New-Brush '#ECFDF5'
      $cardZaloBadge.BorderBrush = New-Brush '#6EE7B7'
      $cardZaloBadgeIcon.Visibility = [System.Windows.Visibility]::Visible
      $cardZaloBadgeText.Foreground = New-Brush '#065F46'
      $cardZaloBadgeText.Text = 'Đã kết nối'
      $dashZaloQrBtn.Content = 'Xem / Đổi Zalo'
      $cardZaloStatus.Text = 'Tài khoản Zalo cá nhân đã kết nối trực tuyến và sẵn sàng nhận/gửi tin nhắn.'
    } else {
      $cardZaloDot.Fill = New-Brush '#D97706'
      $cardZaloBorder.BorderBrush = New-Brush '#E2E8F0'
      $cardZaloBadge.Background = New-Brush '#FFFBEB'
      $cardZaloBadge.BorderBrush = New-Brush '#FDE68A'
      $cardZaloBadgeIcon.Visibility = [System.Windows.Visibility]::Collapsed
      $cardZaloBadgeText.Foreground = New-Brush '#B45309'
      $cardZaloBadgeText.Text = '● Chưa đăng nhập'
      $dashZaloQrBtn.Content = 'Quét QR Zalo'
      $cardZaloStatus.Text = 'Đã cài plugin Zalo · Bấm "Quét QR Zalo" bên dưới để quét mã đăng nhập ngay.'
    }
  } else {
    $cardZaloDot.Fill = New-Brush '#94A3B8'
    $cardZaloBorder.BorderBrush = New-Brush '#E2E8F0'
    $cardZaloBadge.Background = New-Brush '#F1F5F9'
    $cardZaloBadge.BorderBrush = New-Brush '#E2E8F0'
    $cardZaloBadgeIcon.Visibility = [System.Windows.Visibility]::Collapsed
    $cardZaloBadgeText.Foreground = New-Brush '#64748B'
    $cardZaloBadgeText.Text = 'Chưa cài'
    $dashZaloQrBtn.Content = 'Quét QR Zalo'
    $cardZaloStatus.Text = 'Chưa cài đặt Zalo (bấm nút bên dưới để cài và hiện mã QR đăng nhập).'
  }

  $codexCliOk = if ($dash.PSObject.Properties['CodexCliInstalled']) { [bool]$dash.CodexCliInstalled } else { [bool]$st.CodexInstalled }
  $ideOk = if ($dash.PSObject.Properties['AntigravityInstalled']) { [bool]$dash.AntigravityInstalled } else { [bool]$dash.HasAntigravityShortcut }
  $extOk = if ($dash.PSObject.Properties['CodexExtensionInstalled']) { [bool]$dash.CodexExtensionInstalled } else { [bool]$dash.HasAntigravityShortcut }

  if ($codexCliOk -and $ideOk -and $extOk) {
    $cardCodexDot.Fill = New-Brush '#059669'
    $cardCodexBadge.Background = New-Brush '#ECFDF5'
    $cardCodexBadge.BorderBrush = New-Brush '#A7F3D0'
    $cardCodexBadgeText.Foreground = New-Brush '#065F46'
    $cardCodexBadgeText.Text = '✓ Đã cài đặt'
    $cardCodexStatus.Text = 'Antigravity IDE, Codex Extension & Codex CLI đã sẵn sàng đúng chuẩn hệ điều hành.'
  } elseif ($ideOk -and -not $extOk) {
    $cardCodexDot.Fill = New-Brush '#D97706'
    $cardCodexBadge.Background = New-Brush '#FFFBEB'
    $cardCodexBadge.BorderBrush = New-Brush '#FDE68A'
    $cardCodexBadgeText.Foreground = New-Brush '#B45309'
    $cardCodexBadgeText.Text = '● Thiếu Codex Extension'
    $cardCodexStatus.Text = 'Đã có Antigravity IDE nhưng chưa cài Codex Extension — bấm "Cài / Sửa Antigravity" bên dưới.'
  } elseif ($codexCliOk) {
    $cardCodexDot.Fill = New-Brush '#D97706'
    $cardCodexBadge.Background = New-Brush '#FFFBEB'
    $cardCodexBadge.BorderBrush = New-Brush '#FDE68A'
    $cardCodexBadgeText.Foreground = New-Brush '#B45309'
    $cardCodexBadgeText.Text = '● Thiếu Antigravity IDE'
    $cardCodexStatus.Text = 'Đã có Codex CLI nhưng chưa cài đủ Antigravity IDE & Codex Extension — bấm "Cài / Sửa Antigravity" bên dưới.'
  } else {
    $cardCodexDot.Fill = New-Brush '#D97706'
    $cardCodexBadge.Background = New-Brush '#FFFBEB'
    $cardCodexBadge.BorderBrush = New-Brush '#FDE68A'
    $cardCodexBadgeText.Foreground = New-Brush '#B45309'
    $cardCodexBadgeText.Text = '● Chưa cài'
    $cardCodexStatus.Text = 'Chưa cài Antigravity IDE & Codex CLI — bấm "Cài / Sửa Antigravity" để cài đặt tự động.'
  }

  Update-ZaloGlobalBadges
  $hasCache = ($dash.PSObject.Properties['HasZaloStatusCache'] -and $dash.HasZaloStatusCache)
  if ($st.ZaloInstalled -and (-not $hasCache -or $script:lastZaloSyncAt -lt (Get-Date).AddSeconds(-18))) {
    Start-LiveZaloStatusSync
  }
}

function Stop-ZaloQrSession {
  if ($zaloQrTimer) { $zaloQrTimer.Stop() }
  $script:zaloQrRunning = $false
  if ($script:zaloQrProcess) {
    try {
      if (-not $script:zaloQrProcess.HasExited) {
        Stop-ProcessTreeById $script:zaloQrProcess.Id
        try { $script:zaloQrProcess.Kill() } catch { }
      }
    } catch { }
    try { $script:zaloQrProcess.Dispose() } catch { }
    $script:zaloQrProcess = $null
  }
  if ($script:zaloQrDir -and (Test-Path -LiteralPath $script:zaloQrDir)) {
    Remove-Item -LiteralPath $script:zaloQrDir -Recurse -Force -ErrorAction SilentlyContinue
  }
  $script:zaloQrDir = $null
  $script:zaloQrStateFile = $null
  $script:zaloQrPngFile = $null
  $script:zaloQrLoadedTicks = 0
}

function Get-EmTroLyToolchainExpandedPath {
  $extra = @()
  if ($env:LOCALAPPDATA) {
    $depRoot = Join-Path $env:LOCALAPPDATA 'MemberInstaller\dependencies'
    if (Test-Path -LiteralPath $depRoot -PathType Container) {
      foreach ($d in @(Get-ChildItem -LiteralPath $depRoot -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending)) {
        if ($d.Name -like 'node-v*' -or $d.Name -like 'python*') { $extra += $d.FullName }
        elseif ($d.Name -like 'ffmpeg-*' -and (Test-Path -LiteralPath (Join-Path $d.FullName 'bin') -PathType Container)) { $extra += (Join-Path $d.FullName 'bin') }
      }
    }
    $ocBin = Join-Path $env:LOCALAPPDATA 'OpenClaw\bin'
    if (Test-Path -LiteralPath $ocBin -PathType Container) { $extra += $ocBin }
  }
  $cur = @($env:Path -split ';' | Where-Object { $_ })
  $normal = @($cur | Where-Object { $_ -notlike '*\WindowsApps*' })
  $winApps = @($cur | Where-Object { $_ -like '*\WindowsApps*' })
  $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
  $out = New-Object System.Collections.Generic.List[string]
  foreach ($p in (@($extra) + @($normal) + @($winApps))) {
    $clean = ([string]$p).Trim().Trim('"').TrimEnd('\')
    if ($clean -and $seen.Add($clean)) { [void]$out.Add(([string]$p).Trim()) }
  }
  return ($out -join ';')
}

function Resolve-StoreVideoPython {
  $dependencyRoot = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'MemberInstaller\dependencies' } else { '' }
  $candidates = @(
    $(if ($dependencyRoot) { Join-Path $dependencyRoot 'python312\python.exe' } else { '' }),
    $(if ($dependencyRoot) { Join-Path $dependencyRoot 'python313\python.exe' } else { '' }),
    (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'),
    (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe'),
    (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe'),
    (Join-Path ${env:ProgramFiles} 'Python312\python.exe')
  )
  foreach ($pyCmd in @(Get-Command python.exe -All -CommandType Application -ErrorAction SilentlyContinue)) {
    if ($pyCmd.Source -and $pyCmd.Source -notlike '*\WindowsApps\*') { $candidates += $pyCmd.Source }
  }
  $pyLauncher = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source
  if ($pyLauncher) { $candidates += $pyLauncher }
  foreach ($candidate in @($candidates | Where-Object { $_ } | Select-Object -Unique)) {
    if ($candidate -like '*\WindowsApps\*' -or -not (Test-Path -LiteralPath $candidate -PathType Leaf)) { continue }
    $isPyLauncher = ([IO.Path]::GetFileName($candidate).ToLowerInvariant() -eq 'py.exe')
    $probeArgs = if ($isPyLauncher) { @('-3', '-c', 'import json,sqlite3,venv,sys; sys.exit(0 if sys.version_info >= (3,11) else 1)') } else { @('-c', 'import json,sqlite3,venv,sys; sys.exit(0 if sys.version_info >= (3,11) else 1)') }
    try {
      & $candidate @probeArgs *> $null
      if ($LASTEXITCODE -eq 0) {
        return [pscustomobject]@{ File = [string]$candidate; Prefix = if ($isPyLauncher) { '-3 ' } else { '' } }
      }
    } catch { }
  }
  return $null
}

function Get-StoreVideoComboTag($Combo) {
  if (-not $Combo -or -not $Combo.SelectedItem) { return '' }
  if ($Combo.SelectedItem.Tag) { return [string]$Combo.SelectedItem.Tag }
  return [string]$Combo.SelectedItem.Content
}

function Update-StoreVideoModeState {
  if (-not $storeVideoModeBox -or -not $storeVideoTokenBox) { return }
  $st = Get-EmTroLyInstalledState
  $ocReady = [bool]($st -and $st.OpenClawInstalled)
  $isSeparate = ((Get-StoreVideoComboTag $storeVideoModeBox) -eq 'separate_bot')
  $enableToken = ($isSeparate -or -not $ocReady)
  $storeVideoTokenBox.IsEnabled = $enableToken
  $storeVideoTokenLabel.Foreground = if ($enableToken) { New-Brush '#0F172A' } else { New-Brush '#94A3B8' }
  if (-not $ocReady -and -not $isSeparate) {
    $storeVideoTokenLabel.Text = 'Telegram Bot Token (tùy chọn — nhập để kích hoạt Bot ngay, hoặc để trống cài độc lập)'
  } elseif ($isSeparate) {
    $storeVideoTokenLabel.Text = 'Telegram Bot Token riêng (bỏ trống nếu chưa có sẽ tự mặc định dùng Bot Em Trợ Lý)'
  } else {
    $storeVideoTokenLabel.Text = 'Đang dùng chung Bot Telegram của Em Trợ Lý (chọn Bot riêng bên trái nếu muốn tách Bot)'
  }
}

function Open-StoreVideoStudio([string]$AppIdOverride = '') {
  $activeId = if ($AppIdOverride) { $AppIdOverride } elseif ($script:storeConfigApp -and $script:storeConfigApp.Id) { [string]$script:storeConfigApp.Id } else { 'video-factory-ai' }
  $psExe = Join-Path $PSHOME 'powershell.exe'
  if ($activeId -in @('mc-video', 'openmontage-video')) {
    $relPs1 = if ($activeId -eq 'mc-video') { 'modules\mc-video\installer\install-mc-video.ps1' } else { 'modules\openmontage-video\installer\install-openmontage-video.ps1' }
    $scriptFile = Join-Path $PayloadRoot $relPs1
    if (-not (Test-Path -LiteralPath $scriptFile -PathType Leaf)) {
      Show-Error "Không tìm thấy tệp khởi chạy giao diện: $relPs1"
      return
    }
    $prevPath = $env:Path
    try {
      $env:Path = Get-EmTroLyToolchainExpandedPath
      Start-Process -FilePath $psExe -ArgumentList @('-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden', '-File', $scriptFile, '-OpenOnly') -WindowStyle Hidden | Out-Null
    } catch {
      Show-Error "Không thể mở giao diện ứng dụng: $($_.Exception.Message)"
    } finally {
      $env:Path = $prevPath
    }
    return
  }
  $launcher = Join-Path $PayloadRoot 'modules\video-factory-member\launch-video-factory.ps1'
  if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
    Show-Error 'Không tìm thấy trình khởi chạy Xưởng Video AI trong gói ứng dụng.'
    return
  }
  $prevPath = $env:Path
  try {
    $env:Path = Get-EmTroLyToolchainExpandedPath
    Start-Process -FilePath $psExe -ArgumentList @('-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden', '-File', $launcher, '-Page', 'production') -WindowStyle Hidden | Out-Null
  } catch {
    Show-Error "Không thể mở Xưởng Video AI: $($_.Exception.Message)"
  } finally {
    $env:Path = $prevPath
  }
}

function Clear-StoreVideoConfig {
  if ($storeVideoModeBox) { $storeVideoModeBox.SelectedIndex = 0 }
  foreach ($box in @($storeVideoTokenBox, $storeVideoApiKeyBox, $storeVideoFacebookTokenBox, $storeVideoYoutubeSecretBox)) { if ($box) { $box.Clear() } }
  foreach ($box in @($storeVideoOwnerBox, $storeVideoGroupBox, $storeVideoGoogleSheetBox, $storeVideoGoogleCredBox, $storeVideoGoogleDriveBox, $storeVideoFacebookPageBox, $storeVideoYoutubeChannelBox, $storeVideoYoutubeClientBox)) { if ($box) { $box.Text = '' } }
  foreach ($check in @($storeVideoGoogleCheck, $storeVideoFacebookCheck, $storeVideoYoutubeCheck)) { if ($check) { $check.IsChecked = $false } }
  if ($storeVideoCoreCheck) { $storeVideoCoreCheck.IsChecked = $true }
  Update-StoreVideoModeState
}

function Resolve-StoreVideoApiKey {
  $entered = if ($storeVideoApiKeyBox) { ([string]$storeVideoApiKeyBox.Password).Trim() } else { '' }
  if (-not [string]::IsNullOrWhiteSpace($entered)) { return $entered }
  if (-not [string]::IsNullOrWhiteSpace($script:sessionApiKeyFallback)) {
    return $script:sessionApiKeyFallback.Trim()
  }
  if (Get-Command Get-EmTroLySavedLicenseKey -ErrorAction SilentlyContinue) {
    try {
      $saved = [string](Get-EmTroLySavedLicenseKey)
      if (-not [string]::IsNullOrWhiteSpace($saved)) { return $saved.Trim() }
    } catch { }
  }
  return ''
}

function Read-StoreVideoJson([string]$Path) {
  if ([string]::IsNullOrWhiteSpace($Path) -or -not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $null }
  try { return ([IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8) | ConvertFrom-Json) } catch { return $null }
}

function Update-StoreAppEnvRevealState {
  $mask = if ($storeAppEnvShowCheck) { -not [bool]$storeAppEnvShowCheck.IsChecked } else { $true }
  foreach ($valBox in @($storeAppEnvKeyVals)) {
    if ($valBox) { $valBox.UseSystemPasswordChar = $mask }
  }
}

function Get-StoreAppEnvSocialChannelSummary($EnvState) {
  $values = $EnvState.AllValues
  $labels = @{
    META_APP_ID = 'Meta App ID'
    META_APP_SECRET = 'Meta App Secret'
    GOOGLE_OAUTH_CLIENT_ID = 'Google OAuth Client ID'
    GOOGLE_OAUTH_CLIENT_SECRET = 'Google OAuth Client Secret'
  }
  function Get-MissingLabels([string[]]$Keys) {
    foreach ($key in $Keys) {
      if ([string]::IsNullOrWhiteSpace([string]$values[$key])) { $labels[$key] }
    }
  }

  $facebookMissing = @(Get-MissingLabels @('META_APP_ID', 'META_APP_SECRET'))
  $pageId = ([string]$values['META_PAGE_ID']).Trim()
  $pageToken = ([string]$values['META_ACCESS_TOKEN']).Trim()
  $pageName = ([string]$values['META_PAGE_NAME']).Trim()
  $facebook = if ($pageId -and $pageToken) {
    if (-not $pageName) { $pageName = $pageId }
    "Fanpage đã lưu: $pageName"
  } elseif ($pageToken) {
    'Fanpage: đã có META_ACCESS_TOKEN — bấm Lưu và kết nối kênh để tự nhận Fanpage.'
  } elseif (-not $facebookMissing.Count) {
    'Fanpage: đã có Meta App ID/Secret — hãy cấp quyền và chọn trang.'
  } else {
    'Fanpage: chỉ cần dán META_ACCESS_TOKEN (Generate Access Token) ở ô 1.'
  }

  $googleMissing = @(Get-MissingLabels @('GOOGLE_OAUTH_CLIENT_ID', 'GOOGLE_OAUTH_CLIENT_SECRET'))
  $sheetId = ([string]$values['GOOGLE_SHEET_ID']).Trim()
  $refreshToken = ([string]$values['GOOGLE_OAUTH_REFRESH_TOKEN']).Trim()
  $youtubeId = ([string]$values['YOUTUBE_CHANNEL_ID']).Trim()
  $youtubeName = ([string]$values['YOUTUBE_CHANNEL_NAME']).Trim()
  $google = if ($googleMissing.Count) {
    "Google Sheet và YouTube: cần điền $($googleMissing -join ', ')."
  } elseif ($sheetId -and $refreshToken) {
    if (-not $youtubeName) { $youtubeName = $youtubeId }
    if ($youtubeId) { "Google Sheet đã lưu. Kênh YouTube đã lưu: $youtubeName" }
    else { 'Google Sheet đã lưu. YouTube: chưa lưu kênh.' }
  } else {
    'Google Sheet và YouTube: đã có khóa, hãy cấp quyền Google và chọn kênh YouTube.'
  }
  return "$facebook`n$google"
}

function Get-StoreAppEnvFanpageSummary($EnvState) {
  $values = $EnvState.AllValues
  $token = ([string]$values['META_ACCESS_TOKEN']).Trim()
  $pageId = ([string]$values['META_PAGE_ID']).Trim()
  $pageName = ([string]$values['META_PAGE_NAME']).Trim()
  $appId = ([string]$values['META_APP_ID']).Trim()
  $appSecret = ([string]$values['META_APP_SECRET']).Trim()
  $dryRun = ([string]$values['DRY_RUN']).Trim()
  $paused = ([string]$values['PAUSED']).Trim()
  if (-not $pageName) { $pageName = $pageId }

  $fbLine = if ($token -and $pageId) {
    "Fanpage đã kết nối: $pageName ($pageId)"
  } elseif ($token) {
    'Đã có META_ACCESS_TOKEN — hệ thống sẽ tự nhận Page ID & Tên Fanpage ngay khi kết nối / chạy.'
  } elseif ($appId -and $appSecret) {
    'Đã có Meta App ID/Secret — bấm Lưu & Kiểm tra Fanpage để kết nối.'
  } else {
    'Chưa kết nối Fanpage: chỉ cần dán mã Generate Access Token vào ô META_ACCESS_TOKEN duy nhất ở trên.'
  }
  $modeTxt = if ($dryRun -ieq 'false') { 'LIVE (Trả lời thật)' } else { 'DRY-RUN (Thử nghiệm an toàn)' }
  $runTxt = if ($paused -ieq 'false') { 'Đang chạy' } else { 'Đang tạm dừng (PAUSED)' }
  return "$fbLine`nTrạng thái worker: $runTxt · Chế độ: $modeTxt"
}

function Update-StoreAppEnvFanpageConnectionState($EnvState) {
  if ($storeAppEnvSocialStatusText) {
    $storeAppEnvSocialStatusText.Text = Get-StoreAppEnvFanpageSummary $EnvState
  }
  if ($storeAppEnvOpenSheetBtn) {
    $storeAppEnvOpenSheetBtn.Tag = $null
    $storeAppEnvOpenSheetBtn.Visibility = [System.Windows.Visibility]::Collapsed
  }
  if ($storeAppEnvOpenDashboardBtn) {
    $storeAppEnvOpenDashboardBtn.Visibility = [System.Windows.Visibility]::Collapsed
  }
}

function Update-StoreAppEnvSocialConnectionState($EnvState) {
  $storeAppEnvSocialStatusText.Text = Get-StoreAppEnvSocialChannelSummary $EnvState
  $sheetId = ([string]$EnvState.AllValues['GOOGLE_SHEET_ID']).Trim()
  if ($sheetId -cmatch '^[A-Za-z0-9_-]+$') {
    $storeAppEnvOpenSheetBtn.Tag = "https://docs.google.com/spreadsheets/d/$sheetId/edit"
    $storeAppEnvOpenSheetBtn.Visibility = [System.Windows.Visibility]::Visible
  } else {
    $storeAppEnvOpenSheetBtn.Tag = $null
    $storeAppEnvOpenSheetBtn.Visibility = [System.Windows.Visibility]::Collapsed
  }
  if ($storeAppEnvOpenDashboardBtn) {
    $storeAppEnvOpenDashboardBtn.Visibility = [System.Windows.Visibility]::Collapsed
  }
}

function Update-StoreAppEnvVisibleRows {
  for ($i = 0; $i -lt 6; $i++) {
    if ($i -lt $storeAppEnvKeyRows.Count -and $storeAppEnvKeyRows[$i]) {
      $storeAppEnvKeyRows[$i].Visibility = if ($i -lt $script:storeEnvVisibleKeyCount) { [System.Windows.Visibility]::Visible } else { [System.Windows.Visibility]::Collapsed }
    }
    if ($i -lt $storeAppEnvUrlRows.Count -and $storeAppEnvUrlRows[$i]) {
      $storeAppEnvUrlRows[$i].Visibility = if ($i -lt $script:storeEnvVisibleUrlCount) { [System.Windows.Visibility]::Visible } else { [System.Windows.Visibility]::Collapsed }
    }
  }
  if ($storeAppEnvAddKeyBtn) {
    if ($script:storeEnvVisibleKeyCount -lt 6) {
      $storeAppEnvAddKeyBtn.Content = "＋ Thêm ô API Key ($($script:storeEnvVisibleKeyCount)/6)"
      $storeAppEnvAddKeyBtn.Visibility = [System.Windows.Visibility]::Visible
    } else {
      $storeAppEnvAddKeyBtn.Visibility = [System.Windows.Visibility]::Collapsed
    }
  }
  if ($storeAppEnvAddUrlBtn) {
    if ($script:storeEnvVisibleUrlCount -lt 6) {
      $storeAppEnvAddUrlBtn.Content = "＋ Thêm ô Base URL ($($script:storeEnvVisibleUrlCount)/6)"
      $storeAppEnvAddUrlBtn.Visibility = [System.Windows.Visibility]::Visible
    } else {
      $storeAppEnvAddUrlBtn.Visibility = [System.Windows.Visibility]::Collapsed
    }
  }
}

function Show-StoreAppEnvEditor($App) {
  if (-not $storeAppEnvPanel -or -not $App) { return }
  $script:storeEnvApp = $App
  $envState = Get-EmTroLyAppEnvState -AppOrId $App
  $script:storeEnvLoadedNames = @($envState.LoadedSlotNames)
  $script:storeEnvLoadedUrlNames = @($envState.LoadedUrlSlotNames)
  $appIdLower = ([string]$App.Id).Trim().ToLowerInvariant()
  $isSocialPublisher = ($appIdLower -eq 'social-auto-publisher')
  $isFanpageAutoReply = ($appIdLower -eq 'fanpage-auto-reply')
  $showChannelWizard = ($isSocialPublisher -or $isFanpageAutoReply)

  if ($storeAppEnvTitle) {
    $storeAppEnvTitle.Text = if ($isSocialPublisher) {
      "Cấu hình nền tảng đăng bài · $($App.Name)"
    } elseif ($isFanpageAutoReply) {
      "Cấu hình Chăm Sóc Fanpage AI · $($App.Name)"
    } else {
      "API Key & Base URL (.env) · $($App.Name)"
    }
  }
  if ($storeAppEnvSubtitle) {
    $storeAppEnvSubtitle.Text = if ($isSocialPublisher) {
      'Fanpage chỉ cần 1 ô META_ACCESS_TOKEN; Google Sheet & YouTube cần Client ID + Secret để tạo và đọc bảng lịch đăng. Nếu cần đăng thêm TikTok, bấm "＋ Thêm ô API Key".'
    } elseif ($isFanpageAutoReply) {
      'Chỉ cần dán 1 ô duy nhất META_ACCESS_TOKEN (Generate Access Token) là chạy được ngay. Nếu cần thêm khóa riêng, bấm "＋ Thêm ô API Key".'
    } else {
      'Mặc định hiển thị gọn 1 ô cần dùng — bấm "＋ Thêm ô API Key" nếu cần thêm khóa mở rộng (tối đa 6 khóa & 6 Base URL).'
    }
  }
  if ($storeAppEnvKeySectionLabel) {
    $storeAppEnvKeySectionLabel.Text = if ($isSocialPublisher) {
      'Khóa kết nối chính (1 ô Fanpage + 2 ô Google Sheet & YouTube):'
    } elseif ($isFanpageAutoReply) {
      'Khóa kết nối Fanpage (chỉ cần 1 ô META_ACCESS_TOKEN):'
    } else {
      'Danh sách API Key lưu trong tệp .env:'
    }
  }
  if ($storeAppEnvChannelWizardTitle) {
    $storeAppEnvChannelWizardTitle.Text = if ($isFanpageAutoReply) {
      'Kết nối Fanpage & Điều khiển qua Bot Telegram'
    } else {
      'Kết nối Fanpage và Google Sheet & YouTube'
    }
  }
  if ($storeAppEnvChannelWizardDesc) {
    $storeAppEnvChannelWizardDesc.Text = if ($isFanpageAutoReply) {
      'Dán META_ACCESS_TOKEN ở ô trên rồi bấm Lưu & Kiểm tra Fanpage. Mọi thao tác bật/tắt, nạp tri thức và báo cáo đều điều khiển trực tiếp qua Bot Telegram (/fanpage hoặc nhắn tự nhiên).'
    } else {
      'Lưu các ô vừa điền rồi bấm kết nối: Em Trợ Lý tự nhận Fanpage từ META_ACCESS_TOKEN và mở cấp quyền Google Sheet / YouTube.'
    }
  }
  if ($storeAppEnvChannelWizardBtn) {
    $storeAppEnvChannelWizardBtn.Content = if ($isFanpageAutoReply) {
      'Lưu & Kiểm tra Fanpage'
    } else {
      'Lưu và kết nối kênh'
    }
  }
  if ($storeAppEnvAdvancedHint) {
    $storeAppEnvAdvancedHint.Text = 'Có thể để trống các Base URL khi dùng địa chỉ API mặc định. Bấm "＋ Thêm ô Base URL" nếu cần thêm nhiều endpoint.'
  }
  if ($storeAppEnvPathBox) { $storeAppEnvPathBox.Text = [string]$envState.EnvPath }
  if ($storeAppEnvChannelWizardPanel) {
    $storeAppEnvChannelWizardPanel.Visibility = if ($showChannelWizard) { [System.Windows.Visibility]::Visible } else { [System.Windows.Visibility]::Collapsed }
  }
  if ($isSocialPublisher) { Update-StoreAppEnvSocialConnectionState $envState }
  elseif ($isFanpageAutoReply) { Update-StoreAppEnvFanpageConnectionState $envState }

  $minVisibleKeys = if ($isSocialPublisher) { 3 } else { 1 }
  $highestConfiguredKey = 0
  $highestConfiguredUrl = 0

  for ($i = 0; $i -lt 6; $i++) {
    $slot = if ($i -lt $envState.Slots.Count) { $envState.Slots[$i] } else { $null }
    $slotVal = if ($slot -and $slot.KeyValue) { [string]$slot.KeyValue } else { '' }
    if (-not [string]::IsNullOrWhiteSpace($slotVal)) { $highestConfiguredKey = $i + 1 }
    if ($storeAppEnvSlotLabels[$i]) {
      $storeAppEnvSlotLabels[$i].Text = if ($slot -and $slot.Label) { [string]$slot.Label } else { "API Key $($i + 1)" }
    }
    if ($storeAppEnvKeyNames[$i]) {
      $lockName = ($isFanpageAutoReply -and $i -eq 0) -or ($isSocialPublisher -and $i -lt 3)
      $storeAppEnvKeyNames[$i].IsReadOnly = $lockName
      $storeAppEnvKeyNames[$i].Text = if ($slot -and $slot.KeyName) { [string]$slot.KeyName } else { "API_KEY_$($i + 1)" }
    }
    if ($storeAppEnvKeyVals[$i]) {
      $storeAppEnvKeyVals[$i].Text = $slotVal
    }

    $uslot = if ($i -lt $envState.UrlSlots.Count) { $envState.UrlSlots[$i] } else { $null }
    $uVal = if ($uslot -and $uslot.KeyValue) { [string]$uslot.KeyValue } else { '' }
    if (-not [string]::IsNullOrWhiteSpace($uVal)) { $highestConfiguredUrl = $i + 1 }
    if ($storeAppEnvUrlLabels[$i]) {
      $storeAppEnvUrlLabels[$i].Text = if ($uslot -and $uslot.Label) { [string]$uslot.Label } else { "Base URL $($i + 1)" }
    }
    if ($storeAppEnvUrlNames[$i]) {
      $storeAppEnvUrlNames[$i].Text = if ($uslot -and $uslot.KeyName) { [string]$uslot.KeyName } else { "BASE_URL_$($i + 1)" }
    }
    if ($storeAppEnvUrlVals[$i]) {
      $storeAppEnvUrlVals[$i].Text = $uVal
    }
  }

  $script:storeEnvVisibleKeyCount = [Math]::Min(6, [Math]::Max($minVisibleKeys, $highestConfiguredKey))
  $script:storeEnvVisibleUrlCount = [Math]::Min(6, [Math]::Max(1, $highestConfiguredUrl))
  Update-StoreAppEnvVisibleRows

  if ($storeAppEnvAdvancedBtn) {
    $storeAppEnvAdvancedBtn.Visibility = [System.Windows.Visibility]::Visible
    $expandUrls = ($highestConfiguredUrl -gt 0)
    $storeAppEnvAdvancedPanel.Visibility = if ($expandUrls) { [System.Windows.Visibility]::Visible } else { [System.Windows.Visibility]::Collapsed }
    $storeAppEnvAdvancedBtn.Content = if ($expandUrls) { '▾ Thu gọn Base URL & đường dẫn .env' } else { '▸ Mở rộng Base URL & đường dẫn .env (tùy chọn)' }
  }
  Update-StoreAppEnvRevealState
  if ($storeAppEnvStatusText) {
    if ($envState.Exists) {
      $storeAppEnvStatusText.Foreground = New-Brush '#047857'
      $storeAppEnvStatusText.Text = if ($showChannelWizard) {
        ''
      } else {
        "Đã nạp từ tệp .env ($($envState.ConfiguredCount)/6 API Key, $($envState.ConfiguredUrlCount)/6 Base URL). Anh có thể sửa tên hoặc cập nhật giá trị mới rồi bấm Lưu."
      }
    } else {
      $storeAppEnvStatusText.Foreground = New-Brush '#2563EB'
      $storeAppEnvStatusText.Text = if ($showChannelWizard) {
        ''
      } else {
        'Chưa tạo tệp .env. Nhập API Key hoặc Base URL cần dùng (không bắt buộc điền đủ) rồi bấm Lưu để tự động tạo tệp .env.'
      }
    }
  }
  $storeAppEnvPanel.Visibility = [System.Windows.Visibility]::Visible
  try { $storeAppEnvPanel.BringIntoView() } catch { }
}

function Invoke-SaveStoreAppEnv([switch]$PassThru) {
  if (-not $script:storeEnvApp) { return }
  $slotsInput = @()
  $urlSlotsInput = @()
  for ($i = 0; $i -lt 6; $i++) {
    $nameTxt = if ($storeAppEnvKeyNames[$i]) { [string]$storeAppEnvKeyNames[$i].Text } else { '' }
    $valTxt = if ($storeAppEnvKeyVals[$i]) { [string]$storeAppEnvKeyVals[$i].Text } else { '' }
    $slotsInput += [pscustomobject]@{
      KeyName  = $nameTxt
      KeyValue = $valTxt
    }
    $uNameTxt = if ($storeAppEnvUrlNames[$i]) { [string]$storeAppEnvUrlNames[$i].Text } else { '' }
    $uValTxt = if ($storeAppEnvUrlVals[$i]) { [string]$storeAppEnvUrlVals[$i].Text } else { '' }
    $urlSlotsInput += [pscustomobject]@{
      KeyName  = $uNameTxt
      KeyValue = $uValTxt
    }
  }
  try {
    $savedState = Save-EmTroLyAppEnvSlots -AppOrId $script:storeEnvApp -Slots $slotsInput -PreviousSlotNames $script:storeEnvLoadedNames -UrlSlots $urlSlotsInput -PreviousUrlSlotNames $script:storeEnvLoadedUrlNames
    $script:storeEnvLoadedNames = @($savedState.LoadedSlotNames)
    $script:storeEnvLoadedUrlNames = @($savedState.LoadedUrlSlotNames)
    for ($i = 0; $i -lt 6; $i++) {
      if ($i -lt $savedState.Slots.Count) {
        if ($storeAppEnvKeyNames[$i]) { $storeAppEnvKeyNames[$i].Text = [string]$savedState.Slots[$i].KeyName }
        if ($storeAppEnvKeyVals[$i]) { $storeAppEnvKeyVals[$i].Text = [string]$savedState.Slots[$i].KeyValue }
      }
      if ($i -lt $savedState.UrlSlots.Count) {
        if ($storeAppEnvUrlNames[$i]) { $storeAppEnvUrlNames[$i].Text = [string]$savedState.UrlSlots[$i].KeyName }
        if ($storeAppEnvUrlVals[$i]) { $storeAppEnvUrlVals[$i].Text = [string]$savedState.UrlSlots[$i].KeyValue }
      }
    }
    if ($storeAppEnvPathBox) { $storeAppEnvPathBox.Text = [string]$savedState.EnvPath }
    if ($storeAppEnvStatusText) {
      $storeAppEnvStatusText.Foreground = New-Brush '#047857'
      if ([string]$script:storeEnvApp.Id -eq 'social-auto-publisher') {
        $storeAppEnvStatusText.Text = '✓ Đã lưu cấu hình.'
        Update-StoreAppEnvSocialConnectionState $savedState
      } elseif ([string]$script:storeEnvApp.Id -eq 'fanpage-auto-reply') {
        $storeAppEnvStatusText.Text = '✓ Đã lưu cấu hình Fanpage AI.'
        Update-StoreAppEnvFanpageConnectionState $savedState
      } else {
        $storeAppEnvStatusText.Text = "✓ Đã lưu $($savedState.ConfiguredCount)/6 API Key và $($savedState.ConfiguredUrlCount)/6 Base URL vào tệp .env ($($savedState.EnvPath))."
      }
    }
    if ([string]$script:storeEnvApp.Id -eq 'beatapi-video-mcp') {
      try {
        $beatSyncPs1 = Join-Path $PayloadRoot 'modules\beatapi-video-mcp\installer\install-beatapi-mcp.ps1'
        if (Test-Path -LiteralPath $beatSyncPs1 -PathType Leaf) {
          & $beatSyncPs1 -SyncEnvOnly *> $null
        }
      } catch { }
    }
    if ($PassThru) { return $savedState }
    Update-StoreView
  } catch {
    $errMsg = $_.Exception.Message
    if ($storeAppEnvStatusText) {
      $storeAppEnvStatusText.Foreground = New-Brush '#B91C1C'
      $storeAppEnvStatusText.Text = "Không thể lưu: $errMsg"
    }
    Show-Error $errMsg
  }
}

function Set-StoreVideoMode([string]$Mode) {
  if (-not $storeVideoModeBox) { return }
  $wanted = if ($Mode -eq 'separate_bot') { 'separate_bot' } else { 'existing_bot' }
  for ($i = 0; $i -lt $storeVideoModeBox.Items.Count; $i++) {
    $item = $storeVideoModeBox.Items[$i]
    if ([string]$item.Tag -eq $wanted) {
      $storeVideoModeBox.SelectedIndex = $i
      break
    }
  }
}

function Show-StoreVideoConfig($App, [switch]$ForceReinstall) {
  if (-not $storeAppConfigPanel) { return }
  $script:storeConfigApp = $App
  $script:storeConfigForceUpdate = [bool]$ForceReinstall
  $appId = if ($App -and $App.Id) { [string]$App.Id } else { 'video-factory-ai' }
  $appTitle = if ($App -and $App.Name) { [string]$App.Name } else { 'Xưởng Video AI' }
  $st = Get-EmTroLyInstalledState
  $vfLoc = Get-EmTroLyVideoFactoryLocations -InstalledState $st
  $videoInstalled = if ($appId -eq 'video-factory-ai') { [bool]($App.Installed -or $vfLoc.Installed) } else { [bool]$App.Installed }
  Clear-StoreVideoConfig
  if ($appId -in @('higgsfield-video-mcp', 'beatapi-video-mcp')) { Set-StoreVideoMode 'separate_bot' }

  $activeReadDir = if ($vfLoc.InstalledStateDir) { [string]$vfLoc.InstalledStateDir } elseif ($st -and $st.Root) { [string]$st.Root } else { '' }
  $tgCfgRel = switch ($appId) {
    'mc-video'             { 'phongbanai-video\telegram.json' }
    'openmontage-video'    { 'openmontage-video\telegram.json' }
    'higgsfield-video-mcp' { 'higgsfield-video-mcp\telegram.json' }
    'beatapi-video-mcp'    { 'beatapi-video-mcp\telegram.json' }
    default                { 'video-factory\config\telegram.json' }
  }
  if ($activeReadDir) {
    $moduleCfg = Read-StoreVideoJson (Join-Path $activeReadDir $tgCfgRel)
    if ($moduleCfg) {
      Set-StoreVideoMode ([string]$moduleCfg.mode)
      $inheritFlag = ($moduleCfg.PSObject.Properties['inherit_emtroly_ids'] -and [bool]$moduleCfg.inherit_emtroly_ids)
      if (-not $inheritFlag) {
        $savedCustomOwners = if ($moduleCfg.PSObject.Properties['custom_owner_ids']) { @($moduleCfg.custom_owner_ids) } else { @($moduleCfg.owner_ids) }
        $savedCustomGroups = if ($moduleCfg.PSObject.Properties['custom_group_ids']) { @($moduleCfg.custom_group_ids) } else { @($moduleCfg.group_ids) }
        if ($storeVideoOwnerBox -and $savedCustomOwners.Count -gt 0) { $storeVideoOwnerBox.Text = ($savedCustomOwners -join ',') }
        if ($storeVideoGroupBox -and $savedCustomGroups.Count -gt 0) { $storeVideoGroupBox.Text = ($savedCustomGroups -join ',') }
      }
    }
    if ($appId -eq 'video-factory-ai' -and $videoInstalled) {
      $social = Read-StoreVideoJson (Join-Path $activeReadDir 'video-factory\social_config.json')
      if ($social) {
        $google = $social.google_sheet
        $drive = $social.google_drive
        $facebook = $social.facebook
        $youtube = $social.youtube
        if ($storeVideoGoogleSheetBox -and $google.url) { $storeVideoGoogleSheetBox.Text = [string]$google.url }
        if ($storeVideoGoogleCredBox -and $google.credentials_file) { $storeVideoGoogleCredBox.Text = [string]$google.credentials_file }
        if ($storeVideoGoogleDriveBox -and $drive.folder_url) { $storeVideoGoogleDriveBox.Text = [string]$drive.folder_url }
        if ($storeVideoFacebookPageBox -and $facebook.page_id) { $storeVideoFacebookPageBox.Text = [string]$facebook.page_id }
        if ($storeVideoYoutubeChannelBox -and $youtube.channel_url) { $storeVideoYoutubeChannelBox.Text = [string]$youtube.channel_url }
        if ($storeVideoYoutubeClientBox -and $youtube.client_config_file) {
          $ytClient = Read-StoreVideoJson ([string]$youtube.client_config_file)
          if ($ytClient -and $ytClient.client_id) { $storeVideoYoutubeClientBox.Text = [string]$ytClient.client_id }
        }
        if ($storeVideoGoogleCheck) { $storeVideoGoogleCheck.IsChecked = [bool]($google -or $drive) }
        if ($storeVideoFacebookCheck) { $storeVideoFacebookCheck.IsChecked = [bool]($facebook -and $facebook.enabled) }
        if ($storeVideoYoutubeCheck) { $storeVideoYoutubeCheck.IsChecked = [bool]($youtube -and $youtube.enabled) }
      }
    }
  }

  if ($storeVideoCoreCheck) {
    $storeVideoCoreCheck.Content = "Cài lõi $appTitle"
  }
  if ($storeVideoChannelsExpander) {
    $storeVideoChannelsExpander.Visibility = if ($appId -eq 'video-factory-ai') { [System.Windows.Visibility]::Visible } else { [System.Windows.Visibility]::Collapsed }
  }
  if ($storeVideoApiKeyLabel) {
    $storeVideoApiKeyLabel.Text = switch ($appId) {
      'beatapi-video-mcp'    { 'BeatAPI API Key (lấy tại beatapi.io/dashboard/apikeys — để trống giữ khóa đã lưu)' }
      'higgsfield-video-mcp' { 'Xác thực OAuth do OpenClaw quản lý (không cần nhập API Key tại đây)' }
      default                { 'Provider API Key (để trống dùng khóa đã xác minh hoặc khóa hiện có)' }
    }
  }
  if ($storeVideoApiKeyBox) {
    $storeVideoApiKeyBox.IsEnabled = ($appId -ne 'higgsfield-video-mcp')
    if ([string]::IsNullOrWhiteSpace($storeVideoApiKeyBox.Password)) {
      if ($appId -eq 'beatapi-video-mcp') {
        try {
          $beatEnv = Get-EmTroLyAppEnvState -AppOrId 'beatapi-video-mcp'
          if ($beatEnv -and $beatEnv.AllValues -and $beatEnv.AllValues['BEATAPI_API_KEY']) {
            $storeVideoApiKeyBox.Password = ([string]$beatEnv.AllValues['BEATAPI_API_KEY']).Trim()
          }
        } catch { }
      } elseif ($appId -ne 'higgsfield-video-mcp') {
        $resolvedKey = Resolve-StoreVideoApiKey
        if ($resolvedKey) { $storeVideoApiKeyBox.Password = $resolvedKey }
      }
    }
  }
  $ocReady = [bool]($st -and $st.OpenClawInstalled)
  $defaultOwnerHint = if ($st -and $st.OwnerIds) { [string]$st.OwnerIds } else { 'chưa có' }
  $defaultGroupHint = if ($st -and $st.GroupId) { [string]$st.GroupId } else { 'không đặt' }
  $storeAppConfigTitle.Text = if ($ForceReinstall -and $videoInstalled) { "Cập nhật $appTitle" } elseif ($videoInstalled) { "Cấu hình Telegram · $appTitle" } else { "Cài đặt $appTitle" }
  $storeAppConfigSubtitle.Text = if ($ocReady) {
    "Có thể đặt Bot Telegram riêng, Owner ID riêng hoặc Group ID riêng (thành viên trong Group toàn quyền). Nếu bỏ trống sẽ mặc định dùng của Em Trợ Lý (Owner: $defaultOwnerHint · Group: $defaultGroupHint)."
  } else {
    "Có thể cài đặt $appTitle ngay cả khi chưa cài Em Trợ Lý: để trống Bot Token để chạy độc lập trên máy, hoặc nhập Bot Token để kích hoạt Telegram."
  }
  $storeAppConfigInstallBtn.Content = if ($ForceReinstall -and $videoInstalled) { "Cập nhật $appTitle" } elseif ($videoInstalled) { 'Lưu cấu hình & cập nhật' } else { "Cài $appTitle" }
  if ($storeVideoOpenStudioBtn) {
    $storeVideoOpenStudioBtn.Content = switch ($appId) {
      'mc-video'          { 'Mở Bàn Dựng' }
      'openmontage-video' { 'Mở Studio Web' }
      default             { 'Mở Xưởng Video' }
    }
    $storeVideoOpenStudioBtn.Visibility = if ($videoInstalled -and $appId -notin @('higgsfield-video-mcp', 'beatapi-video-mcp')) { [System.Windows.Visibility]::Visible } else { [System.Windows.Visibility]::Collapsed }
  }
  $storeAppConfigStatusText.Text = if ($videoInstalled) {
    "Đã cài $appTitle. Chỉnh Bot / Owner ID / Group ID bên dưới (hoặc để trống để mặc định theo Em Trợ Lý) rồi bấm 'Lưu cấu hình & cập nhật'."
  } elseif ($ocReady) {
    "Bấm 'Cài $appTitle' ngay để mặc định dùng Bot & ID của Em Trợ Lý, hoặc điền Bot Token / Owner ID / Group ID riêng bên dưới."
  } else {
    "Máy chưa cài Em Trợ Lý — anh vẫn bấm 'Cài $appTitle' bình thường để cài độc lập trên máy."
  }
  $storeAppConfigStatusText.Foreground = New-Brush '#2563EB'
  $storeAppConfigProgressBar.Visibility = [System.Windows.Visibility]::Collapsed
  if (-not $script:storeInstallProcess) { Hide-StoreVideoLogPanel }
  $storeAppConfigPanel.Visibility = [System.Windows.Visibility]::Visible
  Update-StoreVideoModeState
  try { $storeAppConfigPanel.BringIntoView() } catch { }
}

function Get-StoreVideoInstallConfig {
  $appId = if ($script:storeConfigApp -and $script:storeConfigApp.Id) { [string]$script:storeConfigApp.Id } else { 'video-factory-ai' }
  $mode = Get-StoreVideoComboTag $storeVideoModeBox
  $token = if ($storeVideoTokenBox) { $storeVideoTokenBox.Password.Trim() } else { '' }
  $stNow = Get-EmTroLyInstalledState
  $ocReady = [bool]($stNow -and $stNow.OpenClawInstalled)
  $vfLoc = Get-EmTroLyVideoFactoryLocations -InstalledState $stNow
  $owners = if ($storeVideoOwnerBox) { ([string]$storeVideoOwnerBox.Text).Trim() } else { '' }
  $ownerValues = @($owners -split '[,;\s]+' | ForEach-Object { ([string]$_).Trim() } | Where-Object { $_ })
  $badOwners = @($ownerValues | Where-Object { $_ -notmatch '^[1-9][0-9]*$' })
  if ($badOwners.Count -gt 0) { throw "Telegram Owner ID không hợp lệ: $($badOwners -join ', ')" }
  $ownerValues = @($ownerValues | Select-Object -Unique)
  $groupText = if ($storeVideoGroupBox) { ([string]$storeVideoGroupBox.Text).Trim() } else { '' }
  $groupValues = @($groupText -split '[,;\s]+' | ForEach-Object { ([string]$_).Trim() } | Where-Object { $_ })
  $badGroups = @($groupValues | Where-Object { $_ -notmatch '^-[1-9][0-9]*$' })
  if ($badGroups.Count -gt 0) { throw "Telegram Group ID không hợp lệ (phải bắt đầu bằng dấu trừ, VD -1001234567890): $($badGroups -join ', ')" }
  $groupValues = @($groupValues | Select-Object -Unique)

  if (-not $ocReady -and ($ownerValues.Count -eq 0 -or $groupValues.Count -eq 0)) {
    try {
      $draftFallback = if (Get-Command Get-EmTroLySavedSetupDraft -ErrorAction SilentlyContinue) { Get-EmTroLySavedSetupDraft } else { $null }
      if ($draftFallback) {
        if ($ownerValues.Count -eq 0 -and $draftFallback.PSObject.Properties['owner_ids'] -and $draftFallback.owner_ids) {
          $ownerValues = @(([string]$draftFallback.owner_ids -split '[,;\s]+') | ForEach-Object { $_.Trim() } | Where-Object { $_ -match '^[1-9][0-9]*$' } | Select-Object -Unique)
        }
        if ($groupValues.Count -eq 0 -and $draftFallback.PSObject.Properties['group_id'] -and $draftFallback.group_id) {
          $groupValues = @(([string]$draftFallback.group_id -split '[,;\s]+') | ForEach-Object { $_.Trim() } | Where-Object { $_ -match '^-[1-9][0-9]*$' } | Select-Object -Unique)
        }
      }
    } catch { }
  }

  $targetStateDir = [string]$vfLoc.TargetStateDir
  $tokFileName = switch ($appId) {
    'mc-video'             { 'telegram-mc-video.token' }
    'openmontage-video'    { 'telegram-openmontage.token' }
    'higgsfield-video-mcp' { 'telegram-higgsfield.token' }
    'beatapi-video-mcp'    { 'telegram-beatapi-video.token' }
    default                { 'telegram-video.token' }
  }
  $hasExistingSepTok = ($targetStateDir -and (Test-Path -LiteralPath (Join-Path $targetStateDir $tokFileName) -PathType Leaf))
  if ($ocReady -and $mode -eq 'separate_bot' -and [string]::IsNullOrWhiteSpace($token) -and -not $hasExistingSepTok -and $appId -notin @('higgsfield-video-mcp', 'beatapi-video-mcp')) {
    # Automatically fall back to Em Trợ Lý's bot when Bot Token is omitted
    $mode = 'existing_bot'
  }

  $hasMakeReel = ($targetStateDir -and (Test-Path -LiteralPath (Join-Path $targetStateDir 'video-factory\make_reel.py') -PathType Leaf))
  $hasVenvPy = ($targetStateDir -and (Test-Path -LiteralPath (Join-Path $targetStateDir 'video-factory\.venv\Scripts\python.exe') -PathType Leaf))
  $updateOnly = [bool]($hasMakeReel -and $hasVenvPy)
  if (-not $ocReady -and -not [string]::IsNullOrWhiteSpace($token)) {
    $updateOnly = $false
  }
  $vfEnvItems = @()
  if (Get-Command Get-EmTroLyAppEnvState -ErrorAction SilentlyContinue) {
    try {
      $vfEnvState = Get-EmTroLyAppEnvState -AppOrId $appId
      foreach ($vk in $vfEnvState.AllValues.Keys) {
        $vv = [string]$vfEnvState.AllValues[$vk]
        if (-not [string]::IsNullOrWhiteSpace($vv)) {
          $vfEnvItems += [ordered]@{ name = [string]$vk; value = $vv }
        }
      }
    } catch { }
  }
  $enteredBeatKey = if ($appId -eq 'beatapi-video-mcp' -and $storeVideoApiKeyBox) { ([string]$storeVideoApiKeyBox.Password).Trim() } else { '' }
  return [ordered]@{
    app_id = $appId
    mode = $mode
    bot_token = $token
    owner_ids = ($ownerValues -join ',')
    group_ids = ($groupValues -join ',')
    api_key = if ($appId -eq 'beatapi-video-mcp') { $enteredBeatKey } else { Resolve-StoreVideoApiKey }
    beatapi_api_key = $enteredBeatKey
    api_keys = $vfEnvItems
    enable_codex_heal = $true
    install_video_core = $true
    install_google = [bool]($storeVideoGoogleCheck -and $storeVideoGoogleCheck.IsChecked)
    install_facebook = [bool]($storeVideoFacebookCheck -and $storeVideoFacebookCheck.IsChecked)
    install_youtube = [bool]($storeVideoYoutubeCheck -and $storeVideoYoutubeCheck.IsChecked)
    google_sheet_url = if ($storeVideoGoogleSheetBox) { ([string]$storeVideoGoogleSheetBox.Text).Trim() } else { '' }
    google_cred_json = if ($storeVideoGoogleCredBox) { ([string]$storeVideoGoogleCredBox.Text).Trim() } else { '' }
    google_drive_url = if ($storeVideoGoogleDriveBox) { ([string]$storeVideoGoogleDriveBox.Text).Trim() } else { '' }
    fb_page_id = if ($storeVideoFacebookPageBox) { ([string]$storeVideoFacebookPageBox.Text).Trim() } else { '' }
    fb_page_token = if ($storeVideoFacebookTokenBox) { $storeVideoFacebookTokenBox.Password.Trim() } else { '' }
    yt_channel_url = if ($storeVideoYoutubeChannelBox) { ([string]$storeVideoYoutubeChannelBox.Text).Trim() } else { '' }
    yt_client_id = if ($storeVideoYoutubeClientBox) { ([string]$storeVideoYoutubeClientBox.Text).Trim() } else { '' }
    yt_client_secret = if ($storeVideoYoutubeSecretBox) { $storeVideoYoutubeSecretBox.Password.Trim() } else { '' }
    update_only = $updateOnly
  }
}

function Get-StoreVideoLogFilePath {
  if (-not [string]::IsNullOrWhiteSpace($script:storeInstallLogPath) -and (Test-Path -LiteralPath $script:storeInstallLogPath -PathType Leaf)) {
    return $script:storeInstallLogPath
  }
  $candidates = @()
  try {
    $st = Get-EmTroLyInstalledState
    $vfLoc = Get-EmTroLyVideoFactoryLocations -InstalledState $st
    foreach ($base in @($vfLoc.InstalledStateDir, $vfLoc.TargetStateDir)) {
      if (-not [string]::IsNullOrWhiteSpace([string]$base)) {
        $candidates += (Join-Path ([string]$base) 'video-factory\logs\install-latest.log')
      }
    }
  } catch { }
  $fallbackDir = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'EmTroLy\logs' } else { Join-Path ([IO.Path]::GetTempPath()) 'EmTroLy\logs' }
  $fallbackFile = Join-Path $fallbackDir 'video-factory-install-latest.log'
  $candidates += $fallbackFile
  $existing = @(
    $candidates | Select-Object -Unique | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) } |
      ForEach-Object { Get-Item -LiteralPath $_ -ErrorAction SilentlyContinue } |
      Where-Object { $_ } |
      Sort-Object LastWriteTimeUtc -Descending
  )
  if ($existing.Count -gt 0) {
    return [string]$existing[0].FullName
  }
  return $fallbackFile
}

function Redact-StoreVideoLogText([string]$Text) {
  if ([string]::IsNullOrEmpty($Text)) { return '' }
  $out = $Text
  foreach ($sec in @($script:storeInstallSecrets)) {
    if ($sec -and ([string]$sec).Length -ge 8) {
      $out = $out.Replace([string]$sec, '***REDACTED***')
    }
  }
  $out = [regex]::Replace($out, '\b\d{8,12}:[A-Za-z0-9_-]{25,}\b', '***TG_TOKEN***')
  $out = [regex]::Replace($out, '\bsk-[A-Za-z0-9_-]{12,}\b', '***API_KEY***')
  return $out
}

function Append-StoreVideoInstallLog([string]$Line, [switch]$WriteDisk) {
  if ([string]::IsNullOrWhiteSpace($Line)) { return }
  $clean = (Redact-StoreVideoLogText $Line).TrimEnd("`r", "`n")
  if ([string]::IsNullOrEmpty($script:storeInstallLogText)) {
    $script:storeInstallLogText = $clean
  } else {
    $script:storeInstallLogText += "`r`n" + $clean
  }
  if ($storeVideoLogBox) {
    $storeVideoLogBox.Text = $script:storeInstallLogText
    if ($storeVideoLogPanel -and $storeVideoLogPanel.Visibility -eq [System.Windows.Visibility]::Visible) {
      try { $storeVideoLogBox.ScrollToEnd() } catch { }
    }
  }
  if ($WriteDisk -and -not [string]::IsNullOrWhiteSpace($script:storeInstallLogPath)) {
    try {
      $parent = Split-Path -Parent $script:storeInstallLogPath
      if ($parent -and -not (Test-Path -LiteralPath $parent -PathType Container)) {
        [void][IO.Directory]::CreateDirectory($parent)
      }
      [IO.File]::AppendAllText($script:storeInstallLogPath, ($clean + "`r`n"), (New-Object Text.UTF8Encoding($false)))
    } catch { }
  }
}

function Get-StoreVideoBestLogText {
  if (-not [string]::IsNullOrWhiteSpace($script:storeInstallLogText)) {
    return (Redact-StoreVideoLogText $script:storeInstallLogText)
  }
  $logPath = Get-StoreVideoLogFilePath
  if ($logPath -and (Test-Path -LiteralPath $logPath -PathType Leaf)) {
    try {
      $raw = [IO.File]::ReadAllText($logPath, [Text.Encoding]::UTF8)
      if (-not [string]::IsNullOrWhiteSpace($raw)) {
        return (Redact-StoreVideoLogText $raw)
      }
    } catch { }
  }
  try {
    $st = Get-EmTroLyInstalledState
    $vfLoc = Get-EmTroLyVideoFactoryLocations -InstalledState $st
    if ($vfLoc.InstalledVfDir) {
      $workerLog = Join-Path $vfLoc.InstalledVfDir 'logs\worker.log'
      if (Test-Path -LiteralPath $workerLog -PathType Leaf) {
        $tail = @(Get-Content -LiteralPath $workerLog -Encoding UTF8 -Tail 120 -ErrorAction SilentlyContinue) -join "`r`n"
        if (-not [string]::IsNullOrWhiteSpace($tail)) {
          return ("=== Log tiến trình nền Xưởng Video AI ($workerLog) ===`r`n" + (Redact-StoreVideoLogText $tail))
        }
      }
    }
  } catch { }
  return "Chưa có nhật ký cài đặt nào được ghi nhận trên máy này.`r`nKhi anh/chị bấm 'Cài Xưởng Video AI' hoặc 'Lưu cấu hình & cập nhật', toàn bộ tiến trình và chi tiết lỗi sẽ tự động hiển thị trực tiếp tại đây."
}

function Show-StoreVideoLogPanel([switch]$ForceShow) {
  if (-not $storeVideoLogPanel -or -not $storeVideoLogBox) { return }
  $storeVideoLogBox.Text = Get-StoreVideoBestLogText
  $storeVideoLogPanel.Visibility = [System.Windows.Visibility]::Visible
  if ($storeVideoViewLogBtn) { $storeVideoViewLogBtn.Content = 'Ẩn log' }
  if ($storeVideoViewLogTopBtn) { $storeVideoViewLogTopBtn.Content = 'Ẩn log' }
  try {
    $storeVideoLogBox.ScrollToEnd()
    if ($ForceShow) { $storeVideoLogPanel.BringIntoView() }
  } catch { }
}

function Hide-StoreVideoLogPanel {
  if (-not $storeVideoLogPanel) { return }
  $storeVideoLogPanel.Visibility = [System.Windows.Visibility]::Collapsed
  if ($storeVideoViewLogBtn) { $storeVideoViewLogBtn.Content = 'Xem log' }
  if ($storeVideoViewLogTopBtn) { $storeVideoViewLogTopBtn.Content = 'Xem log' }
}

function Toggle-StoreVideoLogPanel {
  if (-not $storeVideoLogPanel) { return }
  if ($storeVideoLogPanel.Visibility -eq [System.Windows.Visibility]::Visible) {
    Hide-StoreVideoLogPanel
  } else {
    Show-StoreVideoLogPanel -ForceShow
  }
}

function Invoke-CopyStoreVideoLog {
  $txt = Get-StoreVideoBestLogText
  try {
    [System.Windows.Clipboard]::SetText($txt)
    if ($storeVideoCopyLogBtn) { $storeVideoCopyLogBtn.Content = '✓ Đã chép' }
  } catch {
    Show-Error "Không thể sao chép vào Clipboard: $($_.Exception.Message)"
  }
}

function Invoke-OpenStoreVideoLogFile {
  $path = Get-StoreVideoLogFilePath
  try {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
      $parent = Split-Path -Parent $path
      if ($parent -and -not (Test-Path -LiteralPath $parent -PathType Container)) {
        [void][IO.Directory]::CreateDirectory($parent)
      }
      [IO.File]::WriteAllText($path, (Get-StoreVideoBestLogText) + "`r`n", (New-Object Text.UTF8Encoding($false)))
    }
    Start-Process -FilePath 'notepad.exe' -ArgumentList @($path) | Out-Null
  } catch {
    Show-Error "Không thể mở tệp log ($path): $($_.Exception.Message)"
  }
}

function Stop-StoreVideoInstall {
  if ($script:storeInstallTimer) { $script:storeInstallTimer.Stop() }
  if ($script:storeInstallProcess) {
    try {
      if (-not $script:storeInstallProcess.HasExited) { Stop-ProcessTreeById $script:storeInstallProcess.Id }
    } catch { }
    try { $script:storeInstallProcess.Dispose() } catch { }
    $script:storeInstallProcess = $null
  }
  if ($script:storeInstallConfigPath -and (Test-Path -LiteralPath $script:storeInstallConfigPath)) {
    Remove-Item -LiteralPath $script:storeInstallConfigPath -Force -ErrorAction SilentlyContinue
  }
  $script:storeInstallConfigPath = ''
  $script:storeInstallOutputBuffer = ''
  $script:storeInstallStdoutTask = $null
  $script:storeInstallStderrTask = $null
  $script:storeInstallStdoutClosed = $false
  $script:storeInstallStderrClosed = $false
  if ($storeAppConfigInstallBtn) { $storeAppConfigInstallBtn.IsEnabled = $true }
  if ($storeAppConfigCloseBtn) { $storeAppConfigCloseBtn.IsEnabled = $true }
}

function Complete-StoreVideoInstall([bool]$Ok, [string]$ErrorMessage = '', [bool]$Standalone = $false) {
  if ($script:storeInstallTimer) { $script:storeInstallTimer.Stop() }
  $proc = $script:storeInstallProcess
  $script:storeInstallProcess = $null
  if ($proc) { try { $proc.Dispose() } catch { } }
  if ($script:storeInstallConfigPath -and (Test-Path -LiteralPath $script:storeInstallConfigPath)) {
    Remove-Item -LiteralPath $script:storeInstallConfigPath -Force -ErrorAction SilentlyContinue
  }
  $script:storeInstallConfigPath = ''
  $script:storeInstallOutputBuffer = ''
  $script:storeInstallStdoutTask = $null
  $script:storeInstallStderrTask = $null
  $script:storeInstallStdoutClosed = $false
  $script:storeInstallStderrClosed = $false
  if ($storeAppConfigInstallBtn) { $storeAppConfigInstallBtn.IsEnabled = $true }
  if ($storeAppConfigCloseBtn) { $storeAppConfigCloseBtn.IsEnabled = $true }
  $storeAppConfigProgressBar.Visibility = [System.Windows.Visibility]::Collapsed
  if ($Ok) {
    $doneAppTitle = if ($script:storeConfigApp -and $script:storeConfigApp.Name) { [string]$script:storeConfigApp.Name } else { 'Xưởng Video AI' }
    Append-StoreVideoInstallLog "[$(Get-Date -Format 'HH:mm:ss')] ✓ Hoàn tất cài đặt / cập nhật $doneAppTitle."
    $storeAppConfigStatusText.Foreground = New-Brush '#047857'
    if ($Standalone) {
      $storeAppConfigStatusText.Text = "✓ Đã cài đặt hoàn tất $doneAppTitle độc lập! Bấm nút Mở để sử dụng ngay trên máy, hoặc cài thêm Em Trợ Lý / nhập Bot Token để điều khiển qua Telegram."
    } else {
      $storeAppConfigStatusText.Text = "✓ Đã cài đặt & cập nhật cấu hình Telegram cho $doneAppTitle thành công! Từ bây giờ anh có thể gửi lệnh qua Bot / Nhóm Telegram đã chọn."
    }
    $storeAppConfigInstallBtn.Content = 'Lưu cấu hình & cập nhật'
    if ($storeVideoOpenStudioBtn) { $storeVideoOpenStudioBtn.Visibility = [System.Windows.Visibility]::Visible }
    Update-StoreView
    Update-DashboardCards
  } else {
    $cleanErr = (Redact-StoreVideoLogText $ErrorMessage).Trim()
    if ($cleanErr) {
      Append-StoreVideoInstallLog "[$(Get-Date -Format 'HH:mm:ss')] ✗ Dừng cài đặt: $cleanErr" -WriteDisk
    } else {
      Append-StoreVideoInstallLog "[$(Get-Date -Format 'HH:mm:ss')] ✗ Quá trình cài đặt kết thúc chưa thành công." -WriteDisk
    }
    $storeAppConfigStatusText.Foreground = New-Brush '#B91C1C'
    $storeAppConfigStatusText.Text = if ($cleanErr) {
      "Không thể hoàn tất cài đặt: $cleanErr"
    } else {
      'Không thể hoàn tất cài đặt. Đã mở nhật ký chi tiết bên dưới — hãy kiểm tra bước báo lỗi và thông số Telegram.'
    }
    Show-StoreVideoLogPanel -ForceShow
  }
}

function Read-StoreVideoInstallOutput {
  $proc = $script:storeInstallProcess
  if (-not $proc) { return }
  try {
    # StreamReader has no ReadExisting method in Windows PowerShell. Poll
    # asynchronous line reads so the WPF dispatcher stays responsive.
    if (-not $script:storeInstallStdoutClosed -and -not $script:storeInstallStdoutTask) {
      $script:storeInstallStdoutTask = $proc.StandardOutput.ReadLineAsync()
    }
    if ($script:storeInstallStdoutTask -and $script:storeInstallStdoutTask.IsCompleted) {
      $line = $script:storeInstallStdoutTask.Result
      $script:storeInstallStdoutTask = $null
      if ($null -eq $line) {
        $script:storeInstallStdoutClosed = $true
      } else {
        $script:storeInstallOutputBuffer += $line + "`n"
      }
    }
    if (-not $script:storeInstallStderrClosed -and -not $script:storeInstallStderrTask) {
      $script:storeInstallStderrTask = $proc.StandardError.ReadLineAsync()
    }
    if ($script:storeInstallStderrTask -and $script:storeInstallStderrTask.IsCompleted) {
      $errLine = $script:storeInstallStderrTask.Result
      $script:storeInstallStderrTask = $null
      if ($null -eq $errLine) {
        $script:storeInstallStderrClosed = $true
      } elseif ($errLine.Trim()) {
        $trimmedErr = $errLine.Trim()
        $script:storeInstallLastError += $trimmedErr + "`n"
        Append-StoreVideoInstallLog "[STDERR] $trimmedErr" -WriteDisk
      }
    }
    while ($script:storeInstallOutputBuffer.Contains("`n")) {
      $line = $script:storeInstallOutputBuffer.Substring(0, $script:storeInstallOutputBuffer.IndexOf("`n")).Trim()
      $script:storeInstallOutputBuffer = $script:storeInstallOutputBuffer.Substring($script:storeInstallOutputBuffer.IndexOf("`n") + 1)
      if (-not $line) { continue }
      try {
        $evt = $line | ConvertFrom-Json
        if ($evt.type -eq 'step') {
          $pct = [Math]::Min(98, [int][Math]::Round((([int]$evt.index + 1) / 7) * 100))
          if ($evt.state -eq 'done') { $pct = [Math]::Min(99, $pct + 5) }
          $storeAppConfigProgressBar.Value = $pct
          $stepText = "Bước $([int]$evt.index + 1)/7 · $([string]$evt.message)"
          $storeAppConfigStatusText.Text = $stepText
          if ($evt.state -eq 'error' -and $evt.message) {
            $script:storeInstallStepError = $stepText
            Append-StoreVideoInstallLog "[LỖI] $stepText"
          }
        } elseif ($evt.type -eq 'log' -and $evt.message) {
          $msgTxt = ([string]$evt.message).Trim()
          $storeAppConfigStatusText.Text = $msgTxt
          if ($msgTxt.StartsWith('✗')) {
            $script:storeInstallStepError = $msgTxt
          }
          Append-StoreVideoInstallLog $msgTxt
        } elseif ($evt.type -eq 'result') {
          $script:storeInstallResult = $evt
          if ($evt.PSObject.Properties['log_path'] -and -not [string]::IsNullOrWhiteSpace([string]$evt.log_path)) {
            $script:storeInstallLogPath = [string]$evt.log_path
          }
        }
      } catch {
        $storeAppConfigStatusText.Text = $line
        Append-StoreVideoInstallLog $line -WriteDisk
      }
    }
    if ($proc.HasExited -and $script:storeInstallStdoutClosed -and $script:storeInstallStderrClosed) {
      $result = $script:storeInstallResult
      $script:storeInstallResult = $null
      $isScriptVideoApp = ($script:storeConfigApp -and ([string]$script:storeConfigApp.Id -in @('mc-video', 'openmontage-video', 'higgsfield-video-mcp', 'beatapi-video-mcp')))
      $ok = if ($isScriptVideoApp) { ($proc.ExitCode -eq 0) } else { ($result -and [bool]$result.ok -and $proc.ExitCode -eq 0) }
      $isStandalone = [bool]($result -and $result.PSObject.Properties['standalone'] -and $result.standalone)
      $errText = if ($result -and $result.PSObject.Properties['error'] -and $result.error) {
        [string]$result.error
      } elseif ($script:storeInstallStepError) {
        [string]$script:storeInstallStepError
      } elseif ($script:storeInstallLastError) {
        [string]$script:storeInstallLastError
      } elseif (-not $ok) {
        "Bộ cài kết thúc với mã thoát $($proc.ExitCode)."
      } else {
        ''
      }
      Complete-StoreVideoInstall $ok $errText $isStandalone
    }
  } catch {
    Complete-StoreVideoInstall $false $_.Exception.Message $false
  }
}

function Start-StoreVideoInstall {
  if ($script:storeInstallProcess) { return }
  try { $cfg = Get-StoreVideoInstallConfig } catch { Show-Error $_.Exception.Message; return }
  $cfgPath = ''
  try {
    $appId = if ($cfg.app_id) { [string]$cfg.app_id } else { 'video-factory-ai' }
    $appTitle = if ($script:storeConfigApp -and $script:storeConfigApp.Name) { [string]$script:storeConfigApp.Name } else { 'Xưởng Video AI' }
    $st = Get-EmTroLyInstalledState
    $vfLoc = Get-EmTroLyVideoFactoryLocations -InstalledState $st
    $targetStateDir = [string]$vfLoc.TargetStateDir
    $logDir = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'EmTroLy\logs' } else { Join-Path ([IO.Path]::GetTempPath()) 'EmTroLy\logs' }
    [void][IO.Directory]::CreateDirectory($logDir)
    $logFilePath = Join-Path $logDir ("$appId-install-latest.log")
    $script:storeInstallSecrets = @($cfg.bot_token, $cfg.api_key, $cfg.fb_page_token, $cfg.yt_client_secret) | Where-Object { $_ }
    $script:storeInstallLogPath = $logFilePath
    $script:storeInstallLogText = ''
    $script:storeInstallStepError = ''
    if ($storeVideoCopyLogBtn) { $storeVideoCopyLogBtn.Content = 'Sao chép log' }
    $headerLine = "=== Phiên cài đặt / cấu hình $appTitle lúc $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ===`r`nChế độ Telegram: $($cfg.mode) · Thư mục OpenClaw: $targetStateDir`r`n"
    try { [IO.File]::WriteAllText($logFilePath, $headerLine, (New-Object Text.UTF8Encoding($false))) } catch { }
    Append-StoreVideoInstallLog $headerLine.TrimEnd()

    $cfgPath = Join-Path ([IO.Path]::GetTempPath()) ('emtroly-video-config-' + [guid]::NewGuid().ToString('N') + '.json')
    [IO.File]::WriteAllText($cfgPath, ($cfg | ConvertTo-Json -Depth 8), (New-Object Text.UTF8Encoding($false)))
    $quote = { param([string]$v) '"' + $v.Replace('"', '\"') + '"' }
    $psi = New-Object System.Diagnostics.ProcessStartInfo

    if ($appId -in @('mc-video', 'openmontage-video', 'higgsfield-video-mcp', 'beatapi-video-mcp', 'blender-video')) {
      $relPs1 = switch ($appId) {
        'mc-video' { 'modules\mc-video\installer\install-mc-video.ps1' }
        'openmontage-video' { 'modules\openmontage-video\installer\install-openmontage-video.ps1' }
        'higgsfield-video-mcp' { 'modules\higgsfield-video-mcp\installer\install-higgsfield-mcp.ps1' }
        'beatapi-video-mcp' { 'modules\beatapi-video-mcp\installer\install-beatapi-mcp.ps1' }
        'blender-video' { 'modules\blender-video\installer\install-blender-video.ps1' }
      }
      $scriptPs1 = Join-Path $PayloadRoot $relPs1
      if (-not (Test-Path -LiteralPath $scriptPs1 -PathType Leaf)) { throw "Không tìm thấy bộ cài $appTitle ($relPs1)." }
      $psi.FileName = (Join-Path $PSHOME 'powershell.exe')
      $psArgs = '-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File ' + (& $quote $scriptPs1) + ' -TelegramConfig ' + (& $quote $cfgPath)
      if (-not [string]::IsNullOrWhiteSpace([string]$cfg.mode)) { $psArgs += ' -TelegramMode ' + (& $quote ([string]$cfg.mode)) }
      if (-not [string]::IsNullOrWhiteSpace([string]$cfg.bot_token)) { $psArgs += ' -BotToken ' + (& $quote ([string]$cfg.bot_token)) }
      if (-not [string]::IsNullOrWhiteSpace([string]$cfg.owner_ids)) { $psArgs += ' -OwnerIds ' + (& $quote ([string]$cfg.owner_ids)) }
      if (-not [string]::IsNullOrWhiteSpace([string]$cfg.group_ids)) { $psArgs += ' -GroupIds ' + (& $quote ([string]$cfg.group_ids)) }
      if ($script:storeConfigForceUpdate) {
        $psArgs += ' -Update'
      } elseif ($script:storeConfigApp -and $script:storeConfigApp.Installed) {
        $psArgs += ' -ConfigureOnly'
      }
      $psi.Arguments = $psArgs
      $psi.WorkingDirectory = (Split-Path -Parent $scriptPs1)
    } else {
      $installerDir = Join-Path $PayloadRoot 'modules\video-factory-member\installer'
      $cliPath = Join-Path $installerDir 'install_cli.py'
      $wrapperPs1 = Join-Path $installerDir 'run-store-install.ps1'
      if (-not (Test-Path -LiteralPath $cliPath -PathType Leaf)) { throw 'Không tìm thấy bộ cài Xưởng Video AI trong gói ứng dụng.' }
      $python = Resolve-StoreVideoPython
      if ($python) {
        $psi.FileName = [string]$python.File
        $psi.Arguments = [string]$python.Prefix + '-X utf8 ' + (& $quote $cliPath) + ' --config ' + (& $quote $cfgPath) + ' --state-dir ' + (& $quote $targetStateDir) + ' --log-file ' + (& $quote $logFilePath)
        Append-StoreVideoInstallLog "Python sử dụng: $($python.File)" -WriteDisk
      } elseif (Test-Path -LiteralPath $wrapperPs1 -PathType Leaf) {
        $psi.FileName = (Join-Path $PSHOME 'powershell.exe')
        $psi.Arguments = '-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File ' + (& $quote $wrapperPs1) + ' -ConfigPath ' + (& $quote $cfgPath) + ' -StateDir ' + (& $quote $targetStateDir) + ' -PayloadRoot ' + (& $quote $PayloadRoot) + ' -LogFile ' + (& $quote $logFilePath)
        Append-StoreVideoInstallLog 'Đang khởi chạy trình nạp Python tự động (run-store-install.ps1)...' -WriteDisk
      } else {
        throw 'Không tìm thấy Python trên máy. Hãy cài Python 3.12 rồi thử lại.'
      }
      $psi.WorkingDirectory = $installerDir
    }
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.EnvironmentVariables['PATH'] = Get-EmTroLyToolchainExpandedPath
    $psi.EnvironmentVariables['PYTHONUTF8'] = '1'
    if ($vfLoc.OpenClawInstalled -and $targetStateDir -and (Test-Path -LiteralPath (Join-Path $targetStateDir 'openclaw.json') -PathType Leaf)) {
      $psi.EnvironmentVariables['OPENCLAW_CONFIG_PATH'] = (Join-Path $targetStateDir 'openclaw.json')
    }
    try {
      $psi.StandardOutputEncoding = [Text.Encoding]::UTF8
      $psi.StandardErrorEncoding = [Text.Encoding]::UTF8
    } catch { }
    $script:storeInstallProcess = [Diagnostics.Process]::Start($psi)
    $script:storeInstallConfigPath = $cfgPath
    $script:storeInstallOutputBuffer = ''
    $script:storeInstallLastError = ''
    $script:storeInstallResult = $null
    $script:storeInstallStdoutTask = $null
    $script:storeInstallStderrTask = $null
    $script:storeInstallStdoutClosed = $false
    $script:storeInstallStderrClosed = $false
    if (-not $script:storeInstallTimer) {
      $script:storeInstallTimer = New-Object System.Windows.Threading.DispatcherTimer
      $script:storeInstallTimer.Interval = [TimeSpan]::FromMilliseconds(150)
      $script:storeInstallTimer.Add_Tick({ Read-StoreVideoInstallOutput })
    }
    $storeAppConfigProgressBar.Visibility = [System.Windows.Visibility]::Visible
    $storeAppConfigProgressBar.IsIndeterminate = ($appId -in @('mc-video', 'openmontage-video', 'higgsfield-video-mcp', 'beatapi-video-mcp', 'blender-video'))
    $storeAppConfigProgressBar.Value = 5
    $storeAppConfigStatusText.Foreground = New-Brush '#2563EB'
    $storeAppConfigStatusText.Text = "Đang khởi động cài đặt / cấu hình $appTitle..."
    $storeAppConfigInstallBtn.IsEnabled = $false
    $storeAppConfigCloseBtn.IsEnabled = $false
    $script:storeInstallTimer.Start()
  } catch {
    if ($cfgPath -and (Test-Path -LiteralPath $cfgPath)) { Remove-Item -LiteralPath $cfgPath -Force -ErrorAction SilentlyContinue }
    $script:storeInstallProcess = $null
    $startErr = $_.Exception.Message
    Append-StoreVideoInstallLog "[LỖI KHỞI ĐỘNG] $startErr" -WriteDisk
    $storeAppConfigStatusText.Foreground = New-Brush '#B91C1C'
    $storeAppConfigStatusText.Text = "Không thể khởi động bộ cài: $startErr"
    Show-StoreVideoLogPanel -ForceShow
    Show-Error "Không thể khởi động bộ cài: $startErr"
  }
}

function Set-NavActive([string]$Key) {
  if ($Key -ne 'zaloqr' -and $script:zaloQrRunning) {
    Stop-ZaloQrSession
  }
  $script:currentView = $Key
  $viewDashboard.Visibility   = [System.Windows.Visibility]::Collapsed
  $viewSetupForm.Visibility   = [System.Windows.Visibility]::Collapsed
  $viewModular.Visibility     = [System.Windows.Visibility]::Collapsed
  if ($viewStore) { $viewStore.Visibility = [System.Windows.Visibility]::Collapsed }
  $viewProgress.Visibility    = [System.Windows.Visibility]::Collapsed
  $viewCodex.Visibility       = [System.Windows.Visibility]::Collapsed
  $viewDiagnostics.Visibility = [System.Windows.Visibility]::Collapsed
  $viewZaloQr.Visibility      = [System.Windows.Visibility]::Collapsed

  foreach ($b in @($navHomeBtn, $navModularBtn, $navStoreBtn, $navSkillsBtn, $navConfigBtn, $navCodexBtn, $navDiagBtn)) {
    if (-not $b) { continue }
    $b.Background = [System.Windows.Media.Brushes]::Transparent
    $b.Foreground = New-Brush '#334155'
    $b.FontWeight = [System.Windows.FontWeights]::Medium
  }

  $activeBtn = $navHomeBtn
  if ($script:installRunning -and $script:activeInstallOrigin -eq 'modular') {
    $activeBtn = $navModularBtn
    $viewModular.Visibility = [System.Windows.Visibility]::Visible
    $activeModLabel = if (Get-Command Get-ModularFriendlyNames -ErrorAction SilentlyContinue) {
      Get-ModularFriendlyNames $script:activeModularComponents
    } else {
      ($script:activeModularComponents -join ', ')
    }
    $headerTitle.Text = 'Cài đặt từng phần thủ công (Lõi)'
    $headerSubtitle.Text = if ($activeModLabel) {
      "Đang chạy riêng: $activeModLabel — chỉ hiển thị tiến trình phần đang cài"
    } else {
      'Đang thực hiện thành phần đã chọn ngay trên tab này'
    }
  } elseif ($script:installRunning -or $script:retryEditor) {
    $viewProgress.Visibility = [System.Windows.Visibility]::Visible
    $installChecklistCard.Visibility = if ($script:currentManageAction) { [System.Windows.Visibility]::Collapsed } else { [System.Windows.Visibility]::Visible }
    $activeBtn = if ($script:isManageMode) { $navHomeBtn } else { $navConfigBtn }
    $headerTitle.Text = if ($script:retryEditor) { 'Tiếp tục cài Antigravity & Codex CLI' } elseif ($script:currentManageAction) { 'Đang thực hiện tác vụ quản lý' } else { 'Đang cài đặt trọn gói từ A–Z' }
    $headerSubtitle.Text = 'Bạn có thể theo dõi từng bước trực quan bên dưới hoặc bấm Dừng lại / Dừng & Thoát bất cứ lúc nào'
  } elseif ($Key -eq 'home') {
    $activeBtn = $navHomeBtn
    if ($script:isManageMode) {
      $viewDashboard.Visibility = [System.Windows.Visibility]::Visible
      $headerTitle.Text = 'Bảng điều khiển tổng quan'
      $headerSubtitle.Text = 'Theo dõi trạng thái trực tiếp các thành phần và thao tác nhanh chỉ với 1 bấm'
      Update-DashboardCards
    } else {
      $viewSetupForm.Visibility = [System.Windows.Visibility]::Visible
      $headerTitle.Text = 'Cài đặt nhanh trọn gói A–Z'
      $headerSubtitle.Text = 'Chọn gói cài 1 chạm — đơn giản tối đa cho khách hàng mới'
      Set-SetupComboMode $script:setupMode
    }
  } elseif ($Key -eq 'modular') {
    $activeBtn = $navModularBtn
    $viewModular.Visibility = [System.Windows.Visibility]::Visible
    $headerTitle.Text = 'Cài đặt từng phần thủ công (Lõi)'
    $headerSubtitle.Text = 'Chọn cài riêng lẻ từng công cụ lõi (Codex CLI · Antigravity IDE · Codex Extension · OpenClaw)'
    if (-not $script:installRunning) {
      [void](Update-ModularCards)
    }
  } elseif ($Key -eq 'store') {
    $activeBtn = $navStoreBtn
    if ($script:storeCategory -eq 'skills') { $script:storeCategory = 'all' }
    if ($viewStore) { $viewStore.Visibility = [System.Windows.Visibility]::Visible }
    $headerTitle.Text = 'Kho ứng dụng mở rộng'
    $headerSubtitle.Text = 'Cài đặt thêm các ứng dụng & gói mở rộng mới của Anh Lập Trình chỉ với 1 chạm'
    Update-StoreView
  } elseif ($Key -eq 'skills') {
    $activeBtn = if ($navSkillsBtn) { $navSkillsBtn } else { $navStoreBtn }
    $script:storeCategory = 'skills'
    if ($viewStore) { $viewStore.Visibility = [System.Windows.Visibility]::Visible }
    $headerTitle.Text = 'Kho Skill Khách Hàng (1 chạm · Đồng bộ GitHub)'
    $lastGh = if (Get-Command Get-EmTroLyLastGitHubSkillSync -ErrorAction SilentlyContinue) { Get-EmTroLyLastGitHubSkillSync } else { $null }
    $headerSubtitle.Text = if ($lastGh -and $lastGh.HasSync) {
      "Nguồn: nhuanlaptrinh/skills · Lần cập nhật GitHub gần nhất: $($lastGh.FormattedTime) · Nhấn 1 nút áp dụng ngay"
    } else {
      'Nhấn 1 nút để áp dụng ngay hoặc bấm "↻ Cập nhật Skill từ GitHub" để kéo bộ kỹ năng mới nhất từ nhuanlaptrinh/skills'
    }
    Update-StoreView
  } elseif ($Key -eq 'config') {
    $activeBtn = $navConfigBtn
    if ($script:isManageMode) {
      $viewSetupForm.Visibility = [System.Windows.Visibility]::Visible
      $headerTitle.Text = 'Cấu hình & Chỉnh sửa nhanh'
      $headerSubtitle.Text = 'Đổi Owner ID, Group ID, Model hoặc Bot Token chỉ trong ~3 giây mà không cần cài lại'
    } else {
      $viewProgress.Visibility = [System.Windows.Visibility]::Visible
      $installChecklistCard.Visibility = [System.Windows.Visibility]::Visible
      $headerTitle.Text = 'Tiến trình cài đặt tự động A–Z'
      $headerSubtitle.Text = 'Danh sách 5 bước cài đặt tự động và cơ chế tự sửa lỗi bằng Codex CLI'
    }
  } elseif ($Key -eq 'codex') {
    $activeBtn = $navCodexBtn
    $viewCodex.Visibility = [System.Windows.Visibility]::Visible
    $headerTitle.Text = 'Chỉnh sửa nhanh bằng Codex CLI'
    $headerSubtitle.Text = 'Chọn thư mục và gõ yêu cầu tiếng Việt — Codex sẽ tự đọc, sửa tệp và kiểm tra giúp bạn'
    [void](Update-CodexAvailability)
  } elseif ($Key -eq 'diag') {
    $activeBtn = $navDiagBtn
    $viewDiagnostics.Visibility = [System.Windows.Visibility]::Visible
    $headerTitle.Text = 'Chẩn đoán hệ thống & Hỗ trợ'
    $headerSubtitle.Text = 'Kiểm tra kết nối mạng, cho Codex tự sửa lỗi hoặc xuất báo cáo hỗ trợ đã ẩn mã bí mật'
  } elseif ($Key -eq 'zaloqr') {
    $activeBtn = $navHomeBtn
    $viewZaloQr.Visibility = [System.Windows.Visibility]::Visible
    $headerTitle.Text = 'Đăng nhập Zalo cá nhân bằng mã QR'
    $headerSubtitle.Text = 'Mã QR được hiển thị trực tiếp tại đây và gửi đồng thời vào Telegram của Chủ sở hữu'
  }

  $activeBtn.Background = New-Brush '#EFF6FF'
  $activeBtn.Foreground = New-Brush '#2563EB'
  $activeBtn.FontWeight = [System.Windows.FontWeights]::Bold
  Set-Buttons
}

function Set-Buttons {
  if ($navHomeLabel) {
    $navHomeLabel.Text = if ($script:isManageMode) { 'Tổng quan' } else { 'Cài đặt nhanh' }
  } else {
    $navHomeBtn.Content = if ($script:isManageMode) { '  Tổng quan' } else { '  Cài đặt nhanh' }
  }
  if ($navConfigLabel) {
    $navConfigLabel.Text = if ($script:isManageMode) { 'Cấu hình nhanh' } else { 'Tiến trình cài đặt' }
  } else {
    $navConfigBtn.Content = if ($script:isManageMode) { '  Cấu hình nhanh' } else { '  Tiến trình cài đặt' }
  }

  foreach ($nb in @($navHomeBtn, $navModularBtn, $navStoreBtn, $navSkillsBtn, $navConfigBtn, $navCodexBtn, $navDiagBtn)) {
    if (-not $nb) { continue }
    $nb.IsEnabled = (-not $script:installRunning -and -not $script:retryEditor)
  }
  foreach ($modCtrl in @($modModelBox, $modSelectAllBtn, $modRefreshBtn, $modInstall1Btn, $modInstall2Btn, $modInstallAgyCliBtn, $modInstall3Btn, $modInstall4Btn, $modConfig4Btn, $modCheck1, $modCheck2, $modCheckAgyCli, $modCheck3, $modZaloCheck, $modTokenPwdBox, $modAutoFetchBtn, $modOwnersBox, $modGroupBox)) {
    if ($modCtrl) { $modCtrl.IsEnabled = (-not $script:installRunning -and -not $script:retryEditor) }
  }
  if ($modCheck4 -and ($script:installRunning -or $script:retryEditor)) {
    $modCheck4.IsEnabled = $false
  }
  if ($sidebarResetAllBtn) {
    $sidebarResetAllBtn.IsEnabled = (-not $script:installRunning)
  }

  $onCodex = ($script:currentView -eq 'codex')
  if ($headerQuickBtn) {
    $headerQuickBtn.Content = if ($onCodex) {
      if ($script:isManageMode) { '← Về Tổng quan' } else { '← Về Cài đặt' }
    } else { 'Mở Codex CLI' }
    $headerQuickBtn.IsEnabled = (-not $script:installRunning -and -not $script:retryEditor)
  }
  if ($headerAlreadyInstalledBtn) {
    $headerAlreadyInstalledBtn.Visibility = if ($script:isManageMode -or $script:installRunning -or $script:retryEditor) {
      [System.Windows.Visibility]::Collapsed
    } else {
      [System.Windows.Visibility]::Visible
    }
    $headerAlreadyInstalledBtn.IsEnabled = (-not $script:installRunning -and -not $script:retryEditor)
  }
  if ($headerUpdateBtn) {
    $headerUpdateBtn.IsEnabled = (-not $script:installRunning -and -not $script:appUpdateChecking -and -not $script:appUpdateDownloading)
  }
  if ($diagCheckUpdateBtn) {
    $diagCheckUpdateBtn.IsEnabled = (-not $script:installRunning -and -not $script:appUpdateChecking -and -not $script:appUpdateDownloading)
  }

  if ($script:isManageMode) {
    $sidebarStatusPill.Background = [System.Windows.Media.Brushes]::Transparent
    $sidebarStatusPill.BorderBrush = [System.Windows.Media.Brushes]::Transparent
    $sidebarStatusDot.Fill = New-Brush '#059669'
    $sidebarStatusText.Text = 'Đã cài đặt · Sẵn sàng'
    $sidebarStatusText.Foreground = New-Brush '#065F46'
  } else {
    $sidebarStatusPill.Background = [System.Windows.Media.Brushes]::Transparent
    $sidebarStatusPill.BorderBrush = [System.Windows.Media.Brushes]::Transparent
    $sidebarStatusDot.Fill = New-Brush '#94A3B8'
    $sidebarStatusText.Text = 'Chưa cài đặt'
    $sidebarStatusText.Foreground = New-Brush '#64748B'
  }
  Update-ZaloGlobalBadges

  # ALWAYS allow stopping & exiting cleanly while running!
  if ($script:installRunning) {
    $footerHintText.Text = 'Đang chạy... Bạn có thể bấm "Dừng lại" hoặc "Dừng & Thoát" bất cứ lúc nào.'
    $stopTaskButton.Visibility = [System.Windows.Visibility]::Visible
    $stopTaskButton.IsEnabled = $true
    $primaryActionBtn.Visibility = [System.Windows.Visibility]::Collapsed
    $cancelButton.Content = 'Dừng & Thoát'
    $cancelButton.Style = $window.FindResource('DangerBtn')
    $cancelButton.MinWidth = 148
    $cancelButton.IsEnabled = $true
    return
  }

  $stopTaskButton.Visibility = [System.Windows.Visibility]::Collapsed

  if ($onCodex -and $script:codexRunning) {
    $cancelButton.Content = 'Dừng & Thoát'
    $cancelButton.Style = $window.FindResource('DangerBtn')
    $cancelButton.MinWidth = 148
  } else {
    $cancelButton.Content = 'Thoát'
    $cancelButton.Style = $window.FindResource('SecondaryBtn')
    $cancelButton.MinWidth = 98
  }
  $cancelButton.IsEnabled = $true

  if ($script:retryEditor) {
    $footerHintText.Text = 'Em Trợ Lý đã chạy tốt. Nhập API Key rồi bấm Thử lại bước Codex.'
    $primaryActionBtn.Visibility = [System.Windows.Visibility]::Visible
    $primaryActionBtn.Content = 'Thử lại bước Codex'
    $primaryActionBtn.IsEnabled = $true
  } elseif ($script:currentView -eq 'skills') {
    $footerHintText.Text = 'Bộ Kỹ Năng Chuẩn đã tự nạp lúc cài đặt · Bấm 1 nút để đồng bộ thêm vào Em Trợ Lý, Codex CLI & Antigravity IDE.'
    $primaryActionBtn.Visibility = [System.Windows.Visibility]::Visible
    $primaryActionBtn.Content = '⚡ Áp dụng trọn bộ Kho Skill'
    $primaryActionBtn.IsEnabled = $true
  } elseif ($onCodex -or $script:currentView -eq 'diag' -or $script:currentView -eq 'zaloqr' -or $script:currentView -eq 'store') {
    $footerHintText.Text = if ($script:currentView -eq 'zaloqr') {
      'Quét mã QR trên màn hình hoặc trong Telegram — tự báo hoàn tất ngay khi đăng nhập.'
    } elseif ($script:currentView -eq 'store') {
      'Mẹo: Thêm ứng dụng mới rất đơn giản chỉ bằng cách cập nhật tệp profiles/apps-catalog.json.'
    } else {
      'Mẹo: Mọi mã bí mật đều được lưu cục bộ an toàn trên máy bạn.'
    }
    $primaryActionBtn.Visibility = [System.Windows.Visibility]::Collapsed
  } elseif ($script:currentView -eq 'modular') {
    $footerHintText.Text = 'Tích chọn các phần cần cài/cập nhật, hoặc bấm trực tiếp "Cài đặt" / "Cập nhật" trên từng dòng.'
    $primaryActionBtn.Visibility = [System.Windows.Visibility]::Visible
    if (Get-Command Get-ModularPrimaryButtonText -ErrorAction SilentlyContinue) {
      $primaryActionBtn.Content = Get-ModularPrimaryButtonText
    } else {
      $primaryActionBtn.Content = 'Cài / Cập nhật phần đã chọn'
    }
    $primaryActionBtn.IsEnabled = $true
  } elseif ($script:isManageMode) {
    $footerHintText.Text = 'Sửa ô nào lưu ô đó (~3 giây) · Giữ nguyên lịch sử & dữ liệu cũ.'
    $primaryActionBtn.Visibility = [System.Windows.Visibility]::Visible
    $primaryActionBtn.Content = if ($script:currentView -eq 'home') { 'Cấu hình nhanh' } else { 'Lưu thay đổi' }
    $primaryActionBtn.IsEnabled = $true
  } else {
    if ($script:setupMode -eq 'dev3') {
      $footerHintText.Text = 'Gói Lập trình AI (3 món) dùng thẳng khóa bản quyền — không cần Telegram.'
      $primaryActionBtn.Content = 'Cài ngay 3 món (1 chạm)'
    } else {
      $footerHintText.Text = 'Mẹo: Dán Bot Token rồi bấm "Lấy ID tự động" — mọi thông số kỹ thuật tự động cấu hình.'
      $primaryActionBtn.Content = 'Cài đặt trọn gói A–Z'
    }
    $primaryActionBtn.Visibility = [System.Windows.Visibility]::Visible
    $primaryActionBtn.IsEnabled = $true
  }
}

function Stop-ActiveRunner([string]$ReasonMessage = 'Đã dừng tiến trình theo yêu cầu của bạn.') {
  $installTimer.Stop()
  $wasOrigin = $script:activeInstallOrigin
  $proc = $script:runnerProcess
  $script:runnerProcess = $null
  $script:installRunning = $false
  $script:currentManageAction = ''
  $script:activeInstallOrigin = ''
  $script:activeModularComponents = @()
  if ($proc) {
    $procId = 0
    try { $procId = [int]$proc.Id } catch { }
    if ($procId -gt 0) { Stop-ProcessTreeById $procId }
    try { if (-not $proc.HasExited) { $proc.Kill() } } catch { }
    try { [void]$proc.WaitForExit(2000) } catch { }
    try { $proc.Dispose() } catch { }
  }
  Cleanup-Secret
  $installProgressBar.IsIndeterminate = $false
  if ($modProgressBar) { $modProgressBar.IsIndeterminate = $false }
  if (-not [string]::IsNullOrWhiteSpace($ReasonMessage)) {
    $statusText.Text = $ReasonMessage
  }
  if (-not $script:retryEditor -and -not $script:installCompleted) {
    $script:resultCode = 2
  }
  if ($wasOrigin -eq 'modular') {
    if ($modProgressCard) {
      $modProgressCard.Background = New-Brush '#FFFBEB'
      $modProgressCard.BorderBrush = New-Brush '#FDE68A'
      $modProgressCard.Visibility = [System.Windows.Visibility]::Visible
    }
    if ($modActiveCompPill) {
      $modActiveCompPill.Background = New-Brush '#FEF3C7'
      $modActiveCompPill.BorderBrush = New-Brush '#FDE68A'
    }
    if ($modActiveCompText) {
      $modActiveCompText.Foreground = New-Brush '#B45309'
      $modActiveCompText.Text = 'Đã dừng'
    }
    if ($modProgressBar) {
      $modProgressBar.Foreground = New-Brush '#D97706'
      $modProgressBar.Background = New-Brush '#FEF3C7'
    }
    if ($modProgressPercentText) {
      $modProgressPercentText.Foreground = New-Brush '#B45309'
      $modProgressPercentText.Text = 'Đã dừng'
    }
    if ($modProgressStatusText -and -not [string]::IsNullOrWhiteSpace($ReasonMessage)) {
      $modProgressStatusText.Text = $ReasonMessage
    }
    if ($modProgressSubText) {
      $modProgressSubText.Text = 'Đã dừng an toàn. Bạn có thể chọn cài lại phần này bất cứ lúc nào.'
    }
    [void](Update-ModularCards)
    Set-NavActive 'modular'
  } else {
    Set-Buttons
  }
  if (-not $script:licenseVerified -and -not $SmokeTest) {
    Show-LicenseGate $ReasonMessage
  }
}

function Save-CurrentFormDraft {
  param([switch]$PreserveExistingSecrets)
  if (-not (Get-Command Save-EmTroLySetupDraft -ErrorAction SilentlyContinue)) { return }
  $tokVal = $tokenBox.Text.Trim()
  $keyVal = $apiKeyBox.Text.Trim()
  if ($PreserveExistingSecrets) {
    $prevDraft = if (Get-Command Get-EmTroLySavedSetupDraft -ErrorAction SilentlyContinue) { Get-EmTroLySavedSetupDraft } else { $null }
    if ([string]::IsNullOrWhiteSpace($tokVal) -and $prevDraft -and $prevDraft.telegram_token) {
      $tokVal = ([string]$prevDraft.telegram_token).Trim()
    }
    if ([string]::IsNullOrWhiteSpace($keyVal)) {
      if ($prevDraft -and $prevDraft.ai_api_key) {
        $keyVal = ([string]$prevDraft.ai_api_key).Trim()
      } elseif (-not [string]::IsNullOrWhiteSpace($script:sessionApiKeyFallback)) {
        $keyVal = $script:sessionApiKeyFallback.Trim()
      }
    }
  }
  $draftObj = [ordered]@{
    telegram_token     = $tokVal
    ai_api_key         = $keyVal
    owner_ids          = $ownersBox.Text.Trim()
    group_id           = $groupBox.Text.Trim()
    model              = ([string]$modelBox.SelectedItem).Trim()
    assistant_name     = $assistantBox.Text.Trim()
    base_url           = $baseUrlBox.Text.Trim().TrimEnd('/')
    gateway_port       = $portBox.Text.Trim()
    qr_owner_id        = $qrOwnerBox.Text.Trim()
    audience           = $audienceBox.Text.Trim()
    addressing         = $addressingBox.Text.Trim()
    style              = $styleBox.Text.Trim()
    configure_zalo     = [bool]$zaloCheck.Checked
    skip_editor        = [bool]$existingEditorCheck.Checked
    accept_full_access = [bool]$fullAccessCheck.Checked
  }
  [void](Save-EmTroLySetupDraft -Draft $draftObj)
  $script:draftDirty = $false
}

function Apply-SavedSetupDraft {
  if ($script:isManageMode -or $script:retryEditor) { return $false }
  if (-not (Get-Command Get-EmTroLySavedSetupDraft -ErrorAction SilentlyContinue)) { return $false }
  $draft = Get-EmTroLySavedSetupDraft
  if (-not $draft) { return $false }

  $script:draftHydrating = $true
  $restoredAny = $false
  try {
    if ($draft.telegram_token) { $tokenBox.Text = [string]$draft.telegram_token; $restoredAny = $true }
    if ($draft.ai_api_key) { $apiKeyBox.Text = [string]$draft.ai_api_key }
    if ($draft.owner_ids) { $ownersBox.Text = [string]$draft.owner_ids; $restoredAny = $true }
    if ($draft.group_id) { $groupBox.Text = [string]$draft.group_id; $restoredAny = $true }
    if ($draft.assistant_name) {
      $assistantBox.Text = [string]$draft.assistant_name
      if ([string]$draft.assistant_name -cne 'Em Trợ Lý' -and [string]$draft.assistant_name -cne 'Trợ lý OpenClaw') { $restoredAny = $true }
    }
    if ($draft.model) {
      for ($i = 0; $i -lt $modelBox.Items.Count; $i++) {
        if ([string]$modelBox.Items[$i] -ieq [string]$draft.model) {
          $modelBox.SelectedIndex = $i
          if ($i -ne 0) { $restoredAny = $true }
          break
        }
      }
    }
    if ($draft.gateway_port) {
      $portBox.Text = [string]$draft.gateway_port
      if ([string]$draft.gateway_port -ne '0') { $restoredAny = $true }
    }
    if ($draft.qr_owner_id) { $qrOwnerBox.Text = [string]$draft.qr_owner_id; $restoredAny = $true }
    if ($draft.audience) { $audienceBox.Text = [string]$draft.audience; $restoredAny = $true }
    if ($draft.addressing) { $addressingBox.Text = [string]$draft.addressing; $restoredAny = $true }
    if ($draft.style) { $styleBox.Text = [string]$draft.style; $restoredAny = $true }
    if ($null -ne $draft.PSObject.Properties['configure_zalo']) {
      $zaloCheck.Checked = [bool]$draft.configure_zalo
    }
    if ($null -ne $draft.PSObject.Properties['skip_editor']) {
      $existingEditorCheck.Checked = [bool]$draft.skip_editor
    }
    if ($null -ne $draft.PSObject.Properties['accept_full_access']) {
      $fullAccessCheck.Checked = [bool]$draft.accept_full_access
    }
  } finally {
    $script:draftHydrating = $false
    $script:draftDirty = $false
  }

  if ($restoredAny) {
    $savedWhen = if ($draft.savedAt) { " ($($draft.savedAt))" } else { '' }
    $savedDraftBannerText.Text = "✓ Đã tự động điền lại các thông số bạn đã nhập ở lần trước$savedWhen — lưu mã hóa an toàn trên máy."
    $savedDraftBanner.Visibility = [System.Windows.Visibility]::Visible
  }
  return $restoredAny
}

function Clear-SavedDraftAction {
  if (Get-Command Clear-EmTroLySavedSetupDraft -ErrorAction SilentlyContinue) {
    Clear-EmTroLySavedSetupDraft
  }
  $script:draftHydrating = $true
  try {
    $tokenBox.Clear()
    $ownersBox.Text = ''
    $groupBox.Text = ''
    $assistantBox.Text = 'Em Trợ Lý'
    $modelBox.SelectedIndex = 0
    $portBox.Text = '0'
    $qrOwnerBox.Text = ''
    $audienceBox.Text = ''
    $addressingBox.Text = ''
    $styleBox.Text = ''
    $zaloCheck.Checked = $true
    $existingEditorCheck.Checked = $false
    $fullAccessCheck.Checked = $false
    if (-not [string]::IsNullOrWhiteSpace($script:sessionApiKeyFallback)) {
      $apiKeyBox.Text = $script:sessionApiKeyFallback
    } else {
      $apiKeyBox.Clear()
    }
    $savedDraftBanner.Visibility = [System.Windows.Visibility]::Collapsed
  } finally {
    $script:draftHydrating = $false
    $script:draftDirty = $false
  }
}

function Apply-ManageModeUI {
  $st = Get-EmTroLyInstalledState
  if (-not $st.OpenClawInstalled) { return }
  $script:isManageMode = $true
  $script:installCompleted = $true
  $script:resultCode = 0
  $script:draftHydrating = $true
  try {
    $assistantBox.Text = $st.AssistantName
    $baseUrlBox.Text = $st.BaseUrl
    for ($i = 0; $i -lt $modelBox.Items.Count; $i++) {
      if ([string]$modelBox.Items[$i] -ieq [string]$st.Model) {
        $modelBox.SelectedIndex = $i
        break
      }
    }
    $ownersBox.Text = $st.OwnerIds
    $groupBox.Text = $st.GroupId
    $portBox.Text = $st.GatewayPort
    $audienceBox.Text = $st.Audience
    $addressingBox.Text = $st.Addressing
    $styleBox.Text = $st.Style
    $fullAccessCheck.Checked = $true
    $zaloCheck.Checked = $st.ZaloInstalled
    if ($st.OwnerIds) {
      $qrOwnerBox.Text = (($ownersBox.Text -split ',')[0]).Trim()
    }
  } finally {
    $script:draftHydrating = $false
    $script:draftDirty = $false
  }

  $manageEditBanner.Visibility = [System.Windows.Visibility]::Visible
  $savedDraftBanner.Visibility = [System.Windows.Visibility]::Collapsed
  if ($setupComboCard) { $setupComboCard.Visibility = [System.Windows.Visibility]::Collapsed }
  if ($setupTelegramCard) { $setupTelegramCard.Visibility = [System.Windows.Visibility]::Visible }
  if ($setupQuickChecksGrid) { $setupQuickChecksGrid.Visibility = [System.Windows.Visibility]::Collapsed }
  if ($setupZaloBox) { $setupZaloBox.Visibility = [System.Windows.Visibility]::Collapsed }
  if ($setupExtraExpander) { $setupExtraExpander.IsExpanded = $true }
  $installOptionsCard.Visibility = [System.Windows.Visibility]::Collapsed
  $tokenFieldLabel.Text = 'Telegram Bot Token mới (để trống = giữ nguyên mã cũ)'
  $apiKeyFieldLabel.Text = 'Provider API Key mới (để trống = giữ nguyên mã cũ)'
  Update-DashboardCards
}

function Enter-InstalledEmTroLyMode {
  if ($script:installRunning -or $script:retryEditor) { return }
  if (-not $script:licenseVerified -and -not $SmokeTest) {
    Show-LicenseGate 'Vui lòng kích hoạt bản quyền trước khi truy cập giao diện Em Trợ Lý đã cài đặt.'
    return
  }
  if (Get-Command Set-EmTroLyAssumedInstalled -ErrorAction SilentlyContinue) {
    [void](Set-EmTroLyAssumedInstalled)
  }
  if ($comboInstalledDot) { $comboInstalledDot.Text = '● ' }
  $script:storeCatalogCache = $null
  Apply-ManageModeUI
  $codexDirBox.Text = Get-CodexDefaultWorkspace
  [void](Update-CodexAvailability)
  [void](Update-ModularCards)
  Set-NavActive 'home'
  if (-not $SmokeTest -and [string]::IsNullOrEmpty($env:TEST_MODE) -and [string]::IsNullOrEmpty($env:EMTROLY_TEST_USERPROFILE)) {
    Start-AsyncUiTask -Params @{ HelperPath = $wizardHelperPath; Root = $PayloadRoot } -Work {
      param($HelperPath, $Root)
      . ([ScriptBlock]::Create([IO.File]::ReadAllText($HelperPath, [System.Text.Encoding]::UTF8)))
      try { [void](Install-EmTroLyAppShortcut -PayloadRoot $Root) } catch { }
      return $true
    } -OnComplete { param($r, $e) }
  }
}

function Exit-InstalledEmTroLyMode {
  if ($script:installRunning -or $script:retryEditor) { return }
  if (Get-Command Clear-EmTroLyAssumedInstalled -ErrorAction SilentlyContinue) {
    Clear-EmTroLyAssumedInstalled
  }
  $stAfter = Get-EmTroLyInstalledState
  if ($stAfter.OpenClawInstalled) {
    Apply-ManageModeUI
    Set-NavActive 'home'
    return
  }
  $script:isManageMode = $false
  $script:installCompleted = $false
  $script:storeCatalogCache = $null
  if ($dashBackToSetupBtn) { $dashBackToSetupBtn.Visibility = [System.Windows.Visibility]::Collapsed }
  $manageEditBanner.Visibility = [System.Windows.Visibility]::Collapsed
  if ($setupComboCard) { $setupComboCard.Visibility = [System.Windows.Visibility]::Visible }
  if ($setupTelegramCard) { $setupTelegramCard.Visibility = [System.Windows.Visibility]::Visible }
  if ($setupQuickChecksGrid) { $setupQuickChecksGrid.Visibility = [System.Windows.Visibility]::Visible }
  if ($setupZaloBox) { $setupZaloBox.Visibility = [System.Windows.Visibility]::Visible }
  if ($setupExtraExpander) { $setupExtraExpander.IsExpanded = $false }
  $installOptionsCard.Visibility = [System.Windows.Visibility]::Visible
  $tokenFieldLabel.Text = 'Telegram Bot Token (tùy chọn — để trống nếu chưa dùng Telegram, hoặc dán mã @BotFather rồi bấm Lấy ID)'
  $apiKeyFieldLabel.Text = 'Provider API Key (dùng chung Em Trợ Lý & Codex CLI)'
  if (-not [string]::IsNullOrWhiteSpace($script:sessionApiKeyFallback) -and [string]::IsNullOrWhiteSpace($apiKeyBox.Text)) {
    $apiKeyBox.Text = $script:sessionApiKeyFallback
  }
  [void](Apply-SavedSetupDraft)
  Set-SetupComboMode 'full'
  [void](Update-CodexAvailability)
  [void](Update-ModularCards)
  Set-NavActive 'home'
}

function Test-FormInputs([bool]$ForManageConfig = $false) {
  if (Get-Command Normalize-EmTroLyCustomerInputs -ErrorAction SilentlyContinue) {
    $normForm = Normalize-EmTroLyCustomerInputs -Inputs @{
      assistant_name = $assistantBox.Text
      base_url       = $baseUrlBox.Text
      model          = [string]$modelBox.SelectedItem
      owner_ids      = $ownersBox.Text
      group_id       = $groupBox.Text
      gateway_port   = $portBox.Text
      qr_owner_id    = $qrOwnerBox.Text
      telegram_token = $tokenBox.Text
      ai_api_key     = $apiKeyBox.Text
      audience       = $audienceBox.Text
      addressing     = $addressingBox.Text
      style          = $styleBox.Text
      configure_zalo = [bool]$zaloCheck.Checked
    }
    $prevHydrate = $script:draftHydrating
    $script:draftHydrating = $true
    try {
      $assistantBox.Text = $normForm.assistant_name
      $baseUrlBox.Text   = $normForm.base_url
      $ownersBox.Text    = $normForm.owner_ids
      $groupBox.Text     = $normForm.group_id
      $portBox.Text      = $normForm.gateway_port
      $qrOwnerBox.Text   = $normForm.qr_owner_id
      if (-not [string]::IsNullOrWhiteSpace($tokenBox.Text)) { $tokenBox.Text = $normForm.telegram_token }
      if (-not [string]::IsNullOrWhiteSpace($apiKeyBox.Text)) { $apiKeyBox.Text = $normForm.ai_api_key }
    } finally {
      $script:draftHydrating = $prevHydrate
    }
  }
  if ([string]::IsNullOrWhiteSpace($assistantBox.Text)) { if ($setupExtraExpander) { $setupExtraExpander.IsExpanded = $true }; Show-Error 'Hãy nhập tên trợ lý hiển thị.'; return $false }
  if ($baseUrlBox.Text.Trim().TrimEnd('/') -cne 'https://codex.anhlaptrinh.vn/v1') { Show-Error 'Chỉ hỗ trợ máy chủ chính thức https://codex.anhlaptrinh.vn/v1.'; return $false }
  if ([string]$modelBox.SelectedItem -notin @('gpt-6.2-sol', 'GPT-6.1-terra', 'gpt-6.2-astra')) { if ($setupExtraExpander) { $setupExtraExpander.IsExpanded = $true }; Show-Error 'Model phải là gpt-6.2-sol, GPT-6.1-terra hoặc gpt-6.2-astra.'; return $false }
  if (-not [string]::IsNullOrWhiteSpace($groupBox.Text) -and $groupBox.Text.Trim() -notmatch '^-[1-9][0-9]*(,-[1-9][0-9]*)*$') { if ($setupExtraExpander) { $setupExtraExpander.IsExpanded = $true }; Show-Error 'Telegram Group ID phải là số âm (ví dụ: -1001234567890, nhiều nhóm cách nhau bởi dấu phẩy), hoặc xóa trống để bỏ qua nếu không dùng nhóm.'; return $false }
  $portVal = 0
  if (-not [int]::TryParse($portBox.Text.Trim(), [ref]$portVal) -or ($portVal -ne 0 -and ($portVal -lt 1024 -or $portVal -gt 65000))) {
    Show-Error 'Cổng Gateway phải là 0 hoặc từ 1024 đến 65000.'
    return $false
  }

  if ($ForManageConfig) {
    $stManageForm = Get-EmTroLyInstalledState
    $hasManageTg = (-not [string]::IsNullOrWhiteSpace($tokenBox.Text)) -or ($stManageForm -and $stManageForm.HasTelegramToken)
    if (-not [string]::IsNullOrWhiteSpace($tokenBox.Text) -and $tokenBox.Text.Trim() -notmatch '^[0-9]{5,}:[A-Za-z0-9_-]{20,}$') {
      Show-Error 'Telegram Bot Token mới không đúng định dạng (hoặc xóa trống để giữ nguyên trạng thái hiện tại).'
      return $false
    }
    if ($hasManageTg) {
      if ($ownersBox.Text.Trim() -notmatch '^[1-9][0-9]*(,[1-9][0-9]*)*$') {
        if ($setupExtraExpander) { $setupExtraExpander.IsExpanded = $true }
        Show-Error 'Khi sử dụng Telegram Bot, hãy nhập ít nhất một Telegram Owner ID hợp lệ (số dương, hoặc bấm "Lấy ID tự động").'
        return $false
      }
    } elseif (-not [string]::IsNullOrWhiteSpace($ownersBox.Text) -and $ownersBox.Text.Trim() -notmatch '^[1-9][0-9]*(,[1-9][0-9]*)*$') {
      if ($setupExtraExpander) { $setupExtraExpander.IsExpanded = $true }
      Show-Error 'Telegram Owner IDs không hợp lệ (hãy nhập số dương hoặc xóa trống nếu không dùng Telegram).'
      return $false
    }
  } else {
    $hasFreshTg = (-not [string]::IsNullOrWhiteSpace($tokenBox.Text))
    if ($hasFreshTg) {
      if ($tokenBox.Text.Trim() -notmatch '^[0-9]{5,}:[A-Za-z0-9_-]{20,}$') {
        Show-Error 'Telegram Bot Token không đúng định dạng (hoặc xóa trống nếu chưa muốn kết nối Telegram).'
        return $false
      }
      if ($ownersBox.Text.Trim() -notmatch '^[1-9][0-9]*(,[1-9][0-9]*)*$') {
        if ($setupExtraExpander) { $setupExtraExpander.IsExpanded = $true }
        Show-Error 'Khi nhập Telegram Bot Token, hãy bấm "Lấy ID tự động" hoặc nhập Telegram Owner IDs (số dương).'
        return $false
      }
    } elseif (-not [string]::IsNullOrWhiteSpace($ownersBox.Text) -and $ownersBox.Text.Trim() -notmatch '^[1-9][0-9]*(,[1-9][0-9]*)*$') {
      if ($setupExtraExpander) { $setupExtraExpander.IsExpanded = $true }
      Show-Error 'Telegram Owner IDs không hợp lệ (hãy nhập số dương hoặc xóa trống nếu chưa dùng Telegram).'
      return $false
    }
    if ([string]::IsNullOrWhiteSpace($apiKeyBox.Text)) { if ($setupExtraExpander) { $setupExtraExpander.IsExpanded = $true }; Show-Error 'Hãy nhập Provider API Key.'; return $false }
    if (-not $fullAccessCheck.Checked) { Show-Error 'Hãy tích xác nhận bạn hiểu và đồng ý cấp quyền Full Exec.'; return $false }
    if ($zaloCheck.Checked) {
      if (-not [string]::IsNullOrWhiteSpace($ownersBox.Text)) {
        if ([string]::IsNullOrWhiteSpace($qrOwnerBox.Text) -or ((',' + $ownersBox.Text.Trim() + ',') -notmatch (',' + [regex]::Escape($qrOwnerBox.Text.Trim()) + ','))) {
          $qrOwnerBox.Text = (($ownersBox.Text -split ',')[0]).Trim()
        }
      }
      if ($hasFreshTg) {
        if ($qrOwnerBox.Text.Trim() -notmatch '^[1-9][0-9]*$' -or ((',' + $ownersBox.Text.Trim() + ',') -notmatch (',' + [regex]::Escape($qrOwnerBox.Text.Trim()) + ','))) {
          Show-Error 'QR Owner ID phải nằm trong danh sách Telegram Owner IDs.'
          return $false
        }
      } elseif (-not [string]::IsNullOrWhiteSpace($qrOwnerBox.Text) -and $qrOwnerBox.Text.Trim() -notmatch '^[1-9][0-9]*$') {
        Show-Error 'QR Owner ID phải là số dương (hoặc xóa trống khi chưa dùng Telegram).'
        return $false
      }
    }
  }
  return $true
}

function Show-LicenseGate([string]$ErrorMessage = '', [switch]$AllowCancel) {
  $script:licenseCanDismiss = ([bool]$AllowCancel -and $script:licenseVerified)
  if (-not $script:licenseCanDismiss) {
    $script:licenseVerified = $false
    $sidebarLicensePill.Visibility = [System.Windows.Visibility]::Collapsed
    if ($sidebarSignOutLicenseBtn) { $sidebarSignOutLicenseBtn.Visibility = [System.Windows.Visibility]::Collapsed }
  }
  $licenseGateOverlay.Visibility = [System.Windows.Visibility]::Visible
  $licenseCheckingBox.Visibility = [System.Windows.Visibility]::Collapsed
  $licenseInputBox.Visibility = [System.Windows.Visibility]::Visible
  $licenseActivateBtn.IsEnabled = $true
  $licenseActivateBtn.Content = 'Kích hoạt & Mở khóa phần mềm'
  $licenseExitBtn.Content = if ($script:licenseCanDismiss) { 'Quay lại' } else { 'Thoát' }
  if ($licenseSignOutBtn) {
    $licenseSignOutBtn.Visibility = if ($script:licenseCanDismiss) { [System.Windows.Visibility]::Visible } else { [System.Windows.Visibility]::Collapsed }
  }
  if ($licenseResetAllBtn) {
    $hasFootprint = (-not $SmokeTest) -and (Get-Command Test-EmTroLyHasAnyFootprint -ErrorAction SilentlyContinue) -and (Test-EmTroLyHasAnyFootprint)
    $licenseResetAllBtn.Visibility = if ($hasFootprint) { [System.Windows.Visibility]::Visible } else { [System.Windows.Visibility]::Collapsed }
  }
  if (-not [string]::IsNullOrWhiteSpace($ErrorMessage)) {
    $licenseMsgBanner.Visibility = [System.Windows.Visibility]::Visible
    $licenseMsgText.Text = $ErrorMessage
  } else {
    $licenseMsgBanner.Visibility = [System.Windows.Visibility]::Collapsed
    $licenseMsgText.Text = ''
  }
}

function Unlock-LicenseGate([string]$VerifiedKey, [switch]$SkipSave) {
  $script:licenseVerified = $true
  $script:licenseCanDismiss = $false
  $script:licenseCheckRunning = $false
  $cleanKey = if (Get-Command Normalize-EmTroLyApiKey -ErrorAction SilentlyContinue) {
    Normalize-EmTroLyApiKey $VerifiedKey
  } elseif ($VerifiedKey) {
    $VerifiedKey.Trim()
  } else { '' }

  # Unlock UI controls FIRST so storage/ACL/dashboard edge cases on VMs or Sandboxes can never leave the gate stuck!
  $licenseActivateBtn.IsEnabled = $true
  $licenseActivateBtn.Content = 'Kích hoạt & Mở khóa phần mềm'
  try { $licenseKeyBox.Clear() } catch { }
  if ($licenseSignOutBtn) { $licenseSignOutBtn.Visibility = [System.Windows.Visibility]::Collapsed }
  if ($licenseResetAllBtn) { $licenseResetAllBtn.Visibility = [System.Windows.Visibility]::Collapsed }
  $licenseMsgBanner.Visibility = [System.Windows.Visibility]::Collapsed
  $licenseGateOverlay.Visibility = [System.Windows.Visibility]::Collapsed
  $sidebarLicensePill.Visibility = [System.Windows.Visibility]::Visible
  if ($sidebarSignOutLicenseBtn) { $sidebarSignOutLicenseBtn.Visibility = [System.Windows.Visibility]::Visible }

  if ($cleanKey) {
    $script:sessionApiKeyFallback = $cleanKey
    if (-not $SkipSave -and (Get-Command Save-EmTroLyLicenseKey -ErrorAction SilentlyContinue)) {
      try { Save-EmTroLyLicenseKey -ApiKey $cleanKey } catch { }
    }
    if (-not $script:isManageMode) {
      $prevHydr = $script:draftHydrating
      $script:draftHydrating = $true
      try {
        if (-not $SkipSave -or [string]::IsNullOrWhiteSpace($apiKeyBox.Text)) {
          $apiKeyBox.Text = $cleanKey
        }
        if ($apiKeyBox.Text.Trim() -ceq $cleanKey) {
          $apiKeyFieldLabel.Text = 'Provider API Key (✓ Đã tự động điền từ khóa kích hoạt trên máy)'
        }
      } catch {
      } finally {
        $script:draftHydrating = $prevHydr
      }
    }
    if ($script:retryEditor -and [string]::IsNullOrWhiteSpace($retryKeyPwdBox.Password)) {
      try { $retryKeyPwdBox.Password = $cleanKey } catch { }
    }
  }
  if ($script:isManageMode) {
    try { Update-DashboardCards } catch { }
  }
  if (-not $SkipSave -and $window.IsLoaded -and (Get-Command Invoke-StartupAutoOpenClawUpgradeIfNeeded -ErrorAction SilentlyContinue)) {
    try { Invoke-StartupAutoOpenClawUpgradeIfNeeded } catch { }
  }
}

function Invoke-UiLicenseSignOut {
  if ($script:installRunning -or $script:codexRunning -or $script:licenseCheckRunning) {
    Show-Error 'Hãy đợi tiến trình đang chạy hoàn tất trước khi thoát bản quyền.'
    return
  }
  $ansOut = [System.Windows.MessageBox]::Show(
    $window,
    "Bạn có muốn thoát bản quyền trên giao diện ứng dụng không?`n`n• Các dịch vụ Em Trợ Lý và công cụ CLI đã cài trước đó vẫn tiếp tục hoạt động bình thường.`n• Giao diện ứng dụng sẽ khóa lại ngay lập tức và bắt buộc phải nhập lại Token API trên codex.anhlaptrinh.vn (kể cả khi tắt đi mở lại).",
    'Xác nhận thoát bản quyền ứng dụng',
    [System.Windows.MessageBoxButton]::YesNo,
    [System.Windows.MessageBoxImage]::Question
  )
  if ($ansOut -ne [System.Windows.MessageBoxResult]::Yes) { return }

  Stop-ZaloQrSession
  if (Get-Command Invoke-EmTroLyLicenseSignOut -ErrorAction SilentlyContinue) {
    Invoke-EmTroLyLicenseSignOut
  }
  $script:licenseVerified = $false
  $script:licenseCanDismiss = $false
  $script:sessionApiKeyFallback = ''
  $prevHyd = $script:draftHydrating
  $script:draftHydrating = $true
  try {
    $apiKeyBox.Clear()
    $retryKeyPwdBox.Clear()
    $licenseKeyBox.Clear()
    if (-not $script:isManageMode) {
      $apiKeyFieldLabel.Text = 'Provider API Key (dùng chung cho Em Trợ Lý & Codex CLI)'
    }
  } finally {
    $script:draftHydrating = $prevHyd
    $script:draftDirty = $false
  }
  Show-LicenseGate 'Đã thoát bản quyền ứng dụng. Vui lòng nhập lại Khóa kích hoạt (Provider API Key trên codex.anhlaptrinh.vn) để mở khóa.'
  [void]$licensePwdBox.Focus()
}

function Ensure-DetachedSessionPayloadForReset {
  if ($env:TEMP -and (Test-Path -LiteralPath $env:TEMP -PathType Container)) {
    try { Set-Location -LiteralPath $env:TEMP -ErrorAction SilentlyContinue } catch { }
    try { [Environment]::CurrentDirectory = $env:TEMP } catch { }
  }
  if (-not $env:LOCALAPPDATA -or -not $PayloadRoot -or -not (Test-Path -LiteralPath $PayloadRoot -PathType Container)) { return }
  $curRootFull = ''
  try { $curRootFull = [IO.Path]::GetFullPath($PayloadRoot).TrimEnd('\') } catch { return }
  $uiRootFull = [IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'EmTroLyUI')).TrimEnd('\')
  $emRootFull = [IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'EmTroLy')).TrimEnd('\')
  if ($curRootFull.StartsWith($uiRootFull, [StringComparison]::OrdinalIgnoreCase) -or
      $curRootFull.StartsWith($emRootFull, [StringComparison]::OrdinalIgnoreCase)) {
    $stageDir = Join-Path $env:TEMP ('emtroly-reset-payload-' + [guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($stageDir)
    Copy-Item -Path (Join-Path $PayloadRoot '*') -Destination $stageDir -Recurse -Force -ErrorAction SilentlyContinue
    $script:detachedPayloadDir = $stageDir
    $script:PayloadRoot = $stageDir
    $script:codexHelperPath = Join-Path $stageDir 'windows-installer\codex-cli.ps1'
    $script:manageHelperPath = Join-Path $stageDir 'windows-installer\manage-instance.ps1'
    $script:autoHealHelperPath = Join-Path $stageDir 'windows-installer\auto-heal-codex.ps1'
    $script:wizardHelperPath = Join-Path $stageDir 'windows-installer\wizard-helpers.ps1'
  }
}

function Invoke-FactoryResetPrompt {
  if ($script:installRunning -or $script:codexRunning -or $script:licenseCheckRunning) {
    Show-Error 'Hãy đợi tiến trình đang chạy hoàn tất trước khi thực hiện Reset cài lại từ đầu.'
    return
  }
  $confirmReset = [System.Windows.MessageBox]::Show(
    $window,
    "Bạn có chắc chắn muốn RESET CÀI LẠI TỪ ĐẦU toàn bộ ứng dụng Em Trợ Lý không?`n`nThao tác này sẽ đưa máy trở về trạng thái trắng tinh 100% giống hệt một người mới chưa từng cài đặt:`n• Dừng Gateway và xóa sạch Em Trợ Lý (OpenClaw), kết nối Telegram & phiên Zalo`n• Gỡ sạch Codex CLI, cấu hình Antigravity & Codex Extension riêng, gói môi trường tải riêng và các lối tắt trên Desktop`n• Xóa toàn bộ thông số lưu nháp, các .env API key ứng dụng và khóa kích hoạt bản quyền trên máy`n`n(Các phần mềm và dữ liệu cá nhân khác ngoài Em Trợ Lý không bị ảnh hưởng.)",
    'Xác nhận Reset cài lại từ đầu (Như máy mới)',
    [System.Windows.MessageBoxButton]::YesNo,
    [System.Windows.MessageBoxImage]::Warning
  )
  if ($confirmReset -ne [System.Windows.MessageBoxResult]::Yes) { return }

  Stop-ZaloQrSession
  if ($liveSyncTimer) { $liveSyncTimer.Stop() }
  if ($script:zaloSyncProc) {
    try { if (-not $script:zaloSyncProc.HasExited) { $script:zaloSyncProc.Kill() } } catch { }
    try { $script:zaloSyncProc.Dispose() } catch { }
    $script:zaloSyncProc = $null
  }
  Ensure-DetachedSessionPayloadForReset
  if ($licenseGateOverlay.Visibility -eq [System.Windows.Visibility]::Visible) {
    $licenseGateOverlay.Visibility = [System.Windows.Visibility]::Collapsed
  }
  Start-ManageAction 'factory-reset'
}

function Set-ModularBadgeVisual($BadgeBorder, $BadgeTextCtrl, [bool]$Installed, [string]$OverrideState = '', [string]$OverrideText = '') {
  if ($OverrideState -eq 'running') {
    $BadgeBorder.Background = New-Brush '#EFF6FF'
    $BadgeBorder.BorderBrush = New-Brush '#93C5FD'
    $BadgeTextCtrl.Foreground = New-Brush '#1D4ED8'
    $BadgeTextCtrl.Text = if ($OverrideText) { $OverrideText } else { '⟳ Đang cài...' }
    return
  }
  if ($OverrideState -eq 'heal') {
    $BadgeBorder.Background = New-Brush '#FFFBEB'
    $BadgeBorder.BorderBrush = New-Brush '#FCD34D'
    $BadgeTextCtrl.Foreground = New-Brush '#B45309'
    $BadgeTextCtrl.Text = if ($OverrideText) { $OverrideText } else { '⟳ Tự sửa lỗi...' }
    return
  }
  if ($OverrideState -eq 'error') {
    $BadgeBorder.Background = New-Brush '#FEF2F2'
    $BadgeBorder.BorderBrush = New-Brush '#FCA5A5'
    $BadgeTextCtrl.Foreground = New-Brush '#DC2626'
    $BadgeTextCtrl.Text = if ($OverrideText) { $OverrideText } else { '✕ Gặp lỗi' }
    return
  }
  if ($Installed) {
    $BadgeBorder.Background = New-Brush '#ECFDF5'
    $BadgeBorder.BorderBrush = New-Brush '#A7F3D0'
    $BadgeTextCtrl.Foreground = New-Brush '#065F46'
    $BadgeTextCtrl.Text = '✓ Đã cài đặt'
  } else {
    $BadgeBorder.Background = New-Brush '#F1F5F9'
    $BadgeBorder.BorderBrush = New-Brush '#E2E8F0'
    $BadgeTextCtrl.Foreground = New-Brush '#475569'
    $BadgeTextCtrl.Text = '○ Chưa cài'
  }
}

function Get-ModularFriendlyNames([string[]]$Components) {
  $labelMap = @{
    'codex-cli'       = '1. Codex CLI'
    'antigravity-ide' = '2. Antigravity IDE'
    'antigravity-cli' = 'Cập nhật Antigravity CLI (agy.exe)'
    'codex-extension' = '3. Codex Extension'
    'openclaw'        = '4. OpenClaw'
  }
  $names = @()
  foreach ($c in @($Components)) {
    if ($labelMap.ContainsKey($c)) { $names += $labelMap[$c] } elseif ($c) { $names += $c }
  }
  return ($names -join ' · ')
}

function Get-ModularCardRefs([string]$ComponentId) {
  switch ($ComponentId) {
    'codex-cli'       { return @{ Badge = $modBadge1; Text = $modBadgeText1; Btn = $modInstall1Btn; Label = '1. Codex CLI riêng' } }
    'antigravity-ide' { return @{ Badge = $modBadge2; Text = $modBadgeText2; Btn = $modInstall2Btn; Label = '2. Antigravity IDE riêng' } }
    'antigravity-cli' { return @{ Badge = $modBadgeAgyCli; Text = $modBadgeTextAgyCli; Btn = $modInstallAgyCliBtn; Label = 'Cập nhật Antigravity CLI (agy.exe)' } }
    'codex-extension' { return @{ Badge = $modBadge3; Text = $modBadgeText3; Btn = $modInstall3Btn; Label = '3. Codex Extension' } }
    'openclaw'        { return @{ Badge = $modBadge4; Text = $modBadgeText4; Btn = $modInstall4Btn; Label = '4. Em Trợ Lý' } }
    default           { return $null }
  }
}

function Get-ModularCheckedState {
  $ms = $script:lastModularStatus
  $picked = @()
  $allInstalled = $true
  $items = @(
    @{ Id = 'codex-cli'; Check = $modCheck1; Installed = ([bool]($ms -and $ms.CodexCliInstalled)) },
    @{ Id = 'antigravity-ide'; Check = $modCheck2; Installed = ([bool]($ms -and $ms.AntigravityInstalled)) },
    @{ Id = 'antigravity-cli'; Check = $modCheckAgyCli; Installed = ([bool]($ms -and $ms.PSObject.Properties['AntigravityCliReady'] -and $ms.AntigravityCliReady)) },
    @{ Id = 'codex-extension'; Check = $modCheck3; Installed = ([bool]($ms -and $ms.CodexExtensionInstalled)) },
    @{ Id = 'openclaw'; Check = $modCheck4; Installed = ([bool]($ms -and $ms.OpenClawInstalled)) }
  )
  foreach ($it in $items) {
    if ($it.Check -and [bool]$it.Check.IsChecked) {
      $picked += $it.Id
      if (-not $it.Installed) { $allInstalled = $false }
    }
  }
  return [pscustomobject]@{
    Picked              = $picked
    AllAlreadyInstalled = ($picked.Count -gt 0 -and $allInstalled)
  }
}

function Get-ModularPrimaryButtonText {
  $st = Get-ModularCheckedState
  if ($st.Picked.Count -eq 0) { return 'Cài / Cập nhật phần đã chọn' }
  if ($st.AllAlreadyInstalled) { return 'Cập nhật các phần đã chọn' }
  return 'Cài đặt các phần đã chọn'
}

function Reset-ModularProgressVisualState([string[]]$Components) {
  $friendly = Get-ModularFriendlyNames $Components
  if ($modFailureActions) { $modFailureActions.Visibility = [System.Windows.Visibility]::Collapsed }
  if ($modCopyErrorBtn) { $modCopyErrorBtn.Content = 'Sao chép lỗi' }
  if ($modProgressCard) {
    $modProgressCard.Background = New-Brush '#EFF6FF'
    $modProgressCard.BorderBrush = New-Brush '#BFDBFE'
    $modProgressCard.Visibility = [System.Windows.Visibility]::Visible
  }
  if ($modActiveCompPill) {
    $modActiveCompPill.Background = New-Brush '#DBEAFE'
    $modActiveCompPill.BorderBrush = New-Brush '#93C5FD'
  }
  if ($modActiveCompText) {
    $modActiveCompText.Foreground = New-Brush '#1D4ED8'
    $modActiveCompText.Text = if ($friendly) { "Đang cài: $friendly" } else { 'Đang cài phần đã chọn' }
  }
  if ($modProgressPercentText) {
    $modProgressPercentText.Foreground = New-Brush '#2563EB'
    $modProgressPercentText.Text = '4%'
  }
  if ($modProgressBar) {
    $modProgressBar.IsIndeterminate = $false
    $modProgressBar.Foreground = New-Brush '#2563EB'
    $modProgressBar.Background = New-Brush '#DBEAFE'
    $modProgressBar.Value = 4
  }
  if ($modProgressStatusText) {
    $modProgressStatusText.Text = if ($friendly) { "Đang khởi động cài riêng $friendly..." } else { 'Đang chuẩn bị...' }
  }
  if ($modProgressSubText) {
    $modProgressSubText.Text = 'Đang chạy trực tiếp ngay trên tab Cài từng phần · Chỉ hiển thị tiến trình của thành phần đang chạy.'
  }
  foreach ($c in @('codex-cli', 'antigravity-ide', 'antigravity-cli', 'codex-extension', 'openclaw')) {
    $refs = Get-ModularCardRefs $c
    if (-not $refs) { continue }
    if ($c -in @($Components)) {
      if ($c -eq $Components[0]) {
        Set-ModularBadgeVisual $refs.Badge $refs.Text $false 'running' '⟳ Đang chạy...'
      } else {
        Set-ModularBadgeVisual $refs.Badge $refs.Text $false 'running' 'Chờ lượt...'
      }
      if ($refs.Btn) { $refs.Btn.Content = 'Đang cài...' }
    }
  }
}

function Update-ModularProgressFromStatus([string]$Message) {
  if ([string]::IsNullOrWhiteSpace($Message)) { return }
  $activeComps = @($script:activeModularComponents)
  if ($activeComps.Count -eq 0) { $activeComps = @('codex-cli') }
  $isHealing = ($Message -match 'Codex CLI đang tự động|Codex CLI đã xử lý|Phát hiện sự cố|tự sửa lỗi')

  if ($modProgressStatusText) { $modProgressStatusText.Text = $Message }
  if ($Message.StartsWith('Hoàn tất:')) {
    if ($modProgressBar) {
      $modProgressBar.IsIndeterminate = $false
      $modProgressBar.Value = 100
      $modProgressBar.Foreground = New-Brush '#059669'
      $modProgressBar.Background = New-Brush '#D1FAE5'
    }
    if ($modProgressPercentText) {
      $modProgressPercentText.Text = '100%'
      $modProgressPercentText.Foreground = New-Brush '#059669'
    }
    return
  }

  $activeComp = $activeComps[0]
  if ($activeComps.Count -gt 1) {
    if ($Message -match 'OpenClaw|Node\.js|Python|FFmpeg|Zalo|/zaloqr|bot Telegram|menu Telegram|Gateway|nâng cấp' -and ('openclaw' -in $activeComps)) {
      $activeComp = 'openclaw'
    } elseif ($Message -match 'Codex Extension' -and ('codex-extension' -in $activeComps)) {
      $activeComp = 'codex-extension'
    } elseif ($Message -match 'Antigravity Runtime CLI|agy\.exe|cli_windows_x64' -and ('antigravity-cli' -in $activeComps)) {
      $activeComp = 'antigravity-cli'
    } elseif ($Message -match 'Antigravity IDE|lối tắt' -and ('antigravity-ide' -in $activeComps)) {
      $activeComp = 'antigravity-ide'
    } elseif ($Message -match 'Codex CLI|gói Codex CLI' -and ('codex-cli' -in $activeComps)) {
      $activeComp = 'codex-cli'
    }
  }

  $compIndex = [Math]::Max(0, [Array]::IndexOf($activeComps, $activeComp))
  $slicePct = 100.0 / [Math]::Max(1, $activeComps.Count)
  $subPct = -1
  if ($Message -match '(?<!\d)(\d{1,3})%') {
    $subPct = [Math]::Max(0, [Math]::Min(100, [int]$Matches[1]))
  }

  $withinRatio = 0.25
  if ($isHealing) {
    $curVal = if ($modProgressBar) { [double]$modProgressBar.Value } else { 20.0 }
    $withinRatio = [Math]::Max(0.25, (($curVal - ($compIndex * $slicePct)) / $slicePct))
  } elseif ($subPct -ge 0) {
    $withinRatio = 0.12 + (0.72 * ($subPct / 100.0))
  } elseif ($Message -match 'bỏ qua không cài lại|đã ở phiên bản mới nhất|đã cài đặt sẵn') {
    $withinRatio = 0.96
  } elseif ($Message -match 'kiểm tra API|máy chủ AI|bot Telegram') {
    $withinRatio = 0.08
  } elseif ($Message -match 'giải nén|kích hoạt|cấu hình khóa API|đăng ký lệnh|menu Telegram|xác nhận|khởi động Gateway') {
    $withinRatio = 0.85
  } elseif ($Message -match 'đang cài Antigravity|đang cài Codex Extension|đang tải và cài OpenClaw|cài đặt|nâng cấp') {
    $withinRatio = 0.62
  } else {
    $withinRatio = 0.35
  }

  $totalPct = [int][Math]::Min(99, [Math]::Max(5, [Math]::Round(($compIndex * $slicePct) + ($slicePct * $withinRatio))))
  if ($modProgressBar) {
    $modProgressBar.IsIndeterminate = ($script:currentManageAction -eq 'auto-heal')
    if (-not $modProgressBar.IsIndeterminate) { $modProgressBar.Value = [Math]::Max([int]$modProgressBar.Value, $totalPct) }
  }
  if ($modProgressPercentText) {
    $modProgressPercentText.Text = if ($modProgressBar -and $modProgressBar.IsIndeterminate) { 'Đang xử lý...' } else { "$($modProgressBar.Value)%" }
  }

  $badgeLabel = if ($isHealing) {
    '⟳ Tự sửa lỗi...'
  } elseif ($subPct -ge 0) {
    "Đang tải $subPct%"
  } else {
    '⟳ Đang cài...'
  }
  $refsAct = Get-ModularCardRefs $activeComp
  if ($modActiveCompText -and $refsAct) {
    $modActiveCompText.Text = if ($isHealing) { "Tự sửa: $($refsAct.Label)" } else { "Đang chạy: $($refsAct.Label)" }
  }
  for ($ci = 0; $ci -lt $activeComps.Count; $ci++) {
    $cid = $activeComps[$ci]
    $refs = Get-ModularCardRefs $cid
    if (-not $refs) { continue }
    if ($ci -lt $compIndex) {
      Set-ModularBadgeVisual $refs.Badge $refs.Text $true
    } elseif ($cid -eq $activeComp) {
      Set-ModularBadgeVisual $refs.Badge $refs.Text $false $(if ($isHealing) { 'heal' } else { 'running' }) $badgeLabel
    } else {
      Set-ModularBadgeVisual $refs.Badge $refs.Text $false 'running' 'Chờ lượt...'
    }
  }
}

function Show-ModularFailureDiagnostics([string]$SummaryMessage, [object]$DiagPayload = $null) {
  if ($modProgressCard) {
    $modProgressCard.Background = New-Brush '#FEF2F2'
    $modProgressCard.BorderBrush = New-Brush '#FCA5A5'
    $modProgressCard.Visibility = [System.Windows.Visibility]::Visible
  }
  if ($modActiveCompPill) {
    $modActiveCompPill.Background = New-Brush '#FEE2E2'
    $modActiveCompPill.BorderBrush = New-Brush '#FCA5A5'
  }
  if ($modActiveCompText) {
    $modActiveCompText.Foreground = New-Brush '#B91C1C'
    $modActiveCompText.Text = 'Gặp sự cố'
  }
  if ($modProgressBar) {
    $modProgressBar.IsIndeterminate = $false
    $modProgressBar.Foreground = New-Brush '#DC2626'
    $modProgressBar.Background = New-Brush '#FEE2E2'
    if ([int]$modProgressBar.Value -lt 15) { $modProgressBar.Value = 25 }
  }
  if ($modProgressPercentText) {
    $modProgressPercentText.Text = 'Gặp sự cố'
    $modProgressPercentText.Foreground = New-Brush '#DC2626'
  }
  if ($modProgressStatusText) {
    $modProgressStatusText.Text = 'Chưa hoàn tất phần đã chọn — xem chi tiết ngay bên dưới.'
  }
  if ($modProgressSubText) {
    $modProgressSubText.Text = 'Các thành phần khác trên máy vẫn được giữ nguyên. Bấm "Thử cài lại phần này" hoặc "Tự sửa lỗi bằng Codex".'
  }

  $stageRaw = if ($DiagPayload -and $DiagPayload.stage) { ([string]$DiagPayload.stage).Trim() } else { '' }
  $stageFriendlyMap = @{
    'codex-cli'    = '1. Codex CLI'
    'editor'       = '2–3. Antigravity IDE / Codex Extension'
    'dependencies' = '4. Môi trường Node.js / Python / FFmpeg'
    'install'      = '4. Em Trợ Lý'
    'openclaw'     = '4. Em Trợ Lý'
    'command'      = '4. Lệnh openclaw'
    'zalo-verify'  = '4. Zalo & /zaloqr'
    'provider'     = 'Kiểm tra API Key & Model'
    'telegram'     = 'Kiểm tra Bot Telegram'
  }
  $activeLabel = Get-ModularFriendlyNames $script:lastModularSelected
  $stepText = if ($stageFriendlyMap.ContainsKey($stageRaw)) { $stageFriendlyMap[$stageRaw] } elseif ($activeLabel) { $activeLabel } else { 'Thành phần đã chọn' }

  $activeSecrets = @()
  foreach ($candSec in @($tokenBox.Text, $apiKeyBox.Text, $script:sessionApiKeyFallback)) {
    if (-not [string]::IsNullOrWhiteSpace($candSec)) { $activeSecrets += $candSec.Trim() }
  }
  if (Get-Command Get-EmTroLySavedLicenseKey -ErrorAction SilentlyContinue) {
    try { $savedK = Get-EmTroLySavedLicenseKey; if ($savedK) { $activeSecrets += $savedK } } catch { }
  }
  $scrubMod = {
    param([string]$T)
    if (Get-Command Remove-SensitiveStrings -ErrorAction SilentlyContinue) {
      return (Remove-SensitiveStrings -Text $T -Secrets $activeSecrets)
    }
    return $T
  }

  $safeSummary = & $scrubMod $SummaryMessage
  $codeRaw = if ($DiagPayload -and $DiagPayload.code) { [string]$DiagPayload.code } else { '' }
  $timeRaw = if ($DiagPayload -and $DiagPayload.timestamp) { [string]$DiagPayload.timestamp } else { (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') }
  $primaryErrRaw = if ($DiagPayload -and $DiagPayload.PSObject.Properties['primaryInstallerError'] -and $DiagPayload.primaryInstallerError) { [string]$DiagPayload.primaryInstallerError } else { '' }
  $healSum = if ($DiagPayload -and $DiagPayload.autoHealSummary) { [string]$DiagPayload.autoHealSummary } else { '' }
  $healErrRaw = if ($DiagPayload -and $DiagPayload.PSObject.Properties['autoHealError'] -and $DiagPayload.autoHealError) { [string]$DiagPayload.autoHealError } else { '' }
  $techRaw = if ($DiagPayload -and $DiagPayload.technicalDetail) { [string]$DiagPayload.technicalDetail } else { '' }
  $safePrimaryErr = & $scrubMod $primaryErrRaw
  $safeHealSum = & $scrubMod $healSum
  $safeHealErr = & $scrubMod $healErrRaw
  $safeTechRaw = & $scrubMod $techRaw

  $lines = New-Object System.Collections.Generic.List[string]
  [void]$lines.Add("Thời điểm ghi nhận : $timeRaw")
  [void]$lines.Add("Thành phần đang cài: $stepText")
  if ($codeRaw) { [void]$lines.Add("Mã chẩn đoán       : $codeRaw") }
  [void]$lines.Add("Tóm tắt thông báo  : $safeSummary")
  if ($safePrimaryErr) {
    [void]$lines.Add("Primary installer error   : $safePrimaryErr")
  }
  if ($safeHealSum) {
    [void]$lines.Add('')
    [void]$lines.Add('--- Ghi chú từ Codex tự sửa lỗi ---')
    [void]$lines.Add($safeHealSum)
  }
  if ($safeHealErr) {
    [void]$lines.Add('')
    [void]$lines.Add('--- Auto-Heal diagnostic error ---')
    [void]$lines.Add($safeHealErr)
  }
  if ($safeTechRaw) {
    [void]$lines.Add('')
    [void]$lines.Add('--- Nhật ký kỹ thuật chi tiết (đã ẩn mã bí mật) ---')
    [void]$lines.Add($safeTechRaw)
  }

  $fullReport = & $scrubMod ($lines -join "`r`n")
  $script:lastInstallErrorDetail = "$safeSummary`n$safeTechRaw".Trim()
  $script:lastFullErrorReport = $fullReport
  if ($modErrorStepText) { $modErrorStepText.Text = $stepText }
  if ($modErrorSummaryHeading) { $modErrorSummaryHeading.Text = $safeSummary }
  if ($modErrorDetailBox) { $modErrorDetailBox.Text = $fullReport }
  if ($modFailureActions) { $modFailureActions.Visibility = [System.Windows.Visibility]::Visible }

  $failedTarget = switch ($stageRaw) {
    'codex-cli'    { 'codex-cli' }
    'editor'       {
      if ('antigravity-cli' -in $script:lastModularSelected -and 'antigravity-ide' -notin $script:lastModularSelected -and 'codex-extension' -notin $script:lastModularSelected) { 'antigravity-cli' }
      elseif ('codex-extension' -in $script:lastModularSelected -and 'antigravity-ide' -notin $script:lastModularSelected) { 'codex-extension' }
      else { 'antigravity-ide' }
    }
    'dependencies' { 'openclaw' }
    'install'      { 'openclaw' }
    'openclaw'     { 'openclaw' }
    'command'      { 'openclaw' }
    'zalo-verify'  { 'openclaw' }
    default        { if ($script:lastModularSelected.Count -gt 0) { $script:lastModularSelected[-1] } else { '' } }
  }
  $refsErr = Get-ModularCardRefs $failedTarget
  if ($refsErr) {
    Set-ModularBadgeVisual $refsErr.Badge $refsErr.Text $false 'error' '✕ Gặp lỗi'
  }
  $codexOutputBox.Text = "=== CHI TIẾT LỖI THÀNH PHẦN GẦN NHẤT ===`r`n`r`n$fullReport"
}

function Update-ModularCards {
  if (-not (Get-Command Get-EmTroLyModularStatus -ErrorAction SilentlyContinue)) { return $null }
  $ms = Get-EmTroLyModularStatus
  if (-not $ms) { return $null }
  $script:lastModularStatus = $ms

  Set-ModularBadgeVisual $modBadge1 $modBadgeText1 ([bool]$ms.CodexCliInstalled)
  $modDetail1.Text = $ms.CodexCliDetail
  $modInstall1Btn.Content = if ($ms.CodexCliInstalled) { 'Cập nhật' } else { 'Cài đặt' }

  $agyCliReady = ($ms.PSObject.Properties['AntigravityCliReady'] -and [bool]$ms.AntigravityCliReady)
  $ideNeedsUpg = ($ms.PSObject.Properties['AntigravityNeedsUpgrade'] -and [bool]$ms.AntigravityNeedsUpgrade)
  $extNeedsUpg = ($ms.PSObject.Properties['CodexExtensionNeedsUpgrade'] -and [bool]$ms.CodexExtensionNeedsUpgrade)
  if ($ms.AntigravityInstalled -and $ideNeedsUpg) {
    $ideTargetVerDisp = if ($ms.PSObject.Properties['AntigravityTargetVersion'] -and $ms.AntigravityTargetVersion) { "v$($ms.AntigravityTargetVersion)" } else { 'mới nhất' }
    Set-ModularBadgeVisual $modBadge2 $modBadgeText2 $false 'heal' "↑ Có bản $ideTargetVerDisp"
    $modInstall2Btn.Content = "Nâng cấp $ideTargetVerDisp"
  } elseif ($ms.AntigravityInstalled -and -not $agyCliReady -and $env:EMTROLY_SKIP_AGY_CLI_PREFETCH -ne '1') {
    Set-ModularBadgeVisual $modBadge2 $modBadgeText2 $false 'heal' '! Thiếu CLI'
    $modInstall2Btn.Content = 'Cập nhật / Bổ sung'
  } else {
    Set-ModularBadgeVisual $modBadge2 $modBadgeText2 ([bool]$ms.AntigravityInstalled)
    $modInstall2Btn.Content = if ($ms.AntigravityInstalled) { 'Kiểm tra / Đồng bộ' } else { 'Cài đặt' }
  }
  $modDetail2.Text = $ms.AntigravityDetail

  if ($modBadgeAgyCli -and $modBadgeTextAgyCli -and $modInstallAgyCliBtn) {
    if ($agyCliReady) {
      Set-ModularBadgeVisual $modBadgeAgyCli $modBadgeTextAgyCli $true
      $modInstallAgyCliBtn.Content = 'Cập nhật'
    } elseif ($ms.AntigravityInstalled) {
      Set-ModularBadgeVisual $modBadgeAgyCli $modBadgeTextAgyCli $false 'heal' '! Cần bổ sung'
      $modInstallAgyCliBtn.Content = 'Cập nhật ngay'
    } else {
      Set-ModularBadgeVisual $modBadgeAgyCli $modBadgeTextAgyCli $false '' '○ Chưa có'
      $modInstallAgyCliBtn.Content = 'Cập nhật bổ sung'
    }
    if ($modDetailAgyCli -and $ms.PSObject.Properties['AntigravityCliDetail']) {
      $modDetailAgyCli.Text = $ms.AntigravityCliDetail
    }
  }

  if ($ms.CodexExtensionInstalled -and $extNeedsUpg) {
    Set-ModularBadgeVisual $modBadge3 $modBadgeText3 $false 'heal' '↑ Có bản mới'
    $modInstall3Btn.Content = 'Nâng cấp'
  } else {
    Set-ModularBadgeVisual $modBadge3 $modBadgeText3 ([bool]$ms.CodexExtensionInstalled)
    $modInstall3Btn.Content = if ($ms.CodexExtensionInstalled) { 'Kiểm tra / Đồng bộ' } else { 'Cài đặt' }
  }
  $modDetail3.Text = $ms.CodexExtensionDetail

  if (-not $script:installRunning) {
    $modCheck1.IsChecked = ((-not [bool]$ms.CodexCliInstalled) -or ($ms.PSObject.Properties['CodexCliNeedsUpgrade'] -and [bool]$ms.CodexCliNeedsUpgrade))
    $modCheck2.IsChecked = ((-not [bool]$ms.AntigravityInstalled) -or $ideNeedsUpg)
    if ($modCheckAgyCli) { $modCheckAgyCli.IsChecked = ([bool]$ms.AntigravityInstalled -and -not $agyCliReady) }
    $modCheck3.IsChecked = ((-not [bool]$ms.CodexExtensionInstalled) -or $extNeedsUpg)
  }

  Set-ModularBadgeVisual $modBadge4 $modBadgeText4 ([bool]$ms.OpenClawInstalled)
  $modDetail4.Text = $ms.OpenClawDetail
  if ($ms.OpenClawInstalled) {
    if ($modConfig4Btn) { $modConfig4Btn.Visibility = [System.Windows.Visibility]::Visible }
    if ($ms.PSObject.Properties['OpenClawNeedsUpgrade'] -and $ms.OpenClawNeedsUpgrade) {
      $modInstall4Btn.Content = "Cập nhật v$($ms.OpenClawTargetVersion)"
      if (-not $script:installRunning) { $modCheck4.IsChecked = $true }
    } else {
      $modInstall4Btn.Content = 'Cập nhật'
      if (-not $script:installRunning) { $modCheck4.IsChecked = $false }
    }
    if (-not $script:installRunning) { $modCheck4.IsEnabled = $true }
    $modOpenClawInputsBox.Visibility = [System.Windows.Visibility]::Collapsed
  } else {
    if ($modConfig4Btn) { $modConfig4Btn.Visibility = [System.Windows.Visibility]::Collapsed }
    $modInstall4Btn.Content = 'Cài đặt'
    if (-not $script:installRunning) { $modCheck4.IsEnabled = $true }
    $modOpenClawInputsBox.Visibility = if ([bool]$modCheck4.IsChecked) { [System.Windows.Visibility]::Visible } else { [System.Windows.Visibility]::Collapsed }
    if ([string]::IsNullOrWhiteSpace($modOwnersBox.Text) -and -not [string]::IsNullOrWhiteSpace($ownersBox.Text)) {
      $modOwnersBox.Text = $ownersBox.Text
    }
    if ([string]::IsNullOrWhiteSpace($modGroupBox.Text) -and -not [string]::IsNullOrWhiteSpace($groupBox.Text)) {
      $modGroupBox.Text = $groupBox.Text
    }
    if ([string]::IsNullOrWhiteSpace($modTokenPwdBox.Password) -and -not [string]::IsNullOrWhiteSpace($tokenBox.Text)) {
      $modTokenPwdBox.Password = $tokenBox.Text
    }
  }
  if ($script:currentView -eq 'modular' -and -not $script:installRunning -and $primaryActionBtn) {
    $primaryActionBtn.Content = Get-ModularPrimaryButtonText
  }
  return $ms
}

function Test-ShouldSelfUpdateBeforeInstall {
  if ($SmokeTest -or $env:EMTROLY_DISABLE_AUTO_UPDATE_CHECK -eq '1' -or -not [string]::IsNullOrEmpty($env:TEST_MODE)) {
    return $false
  }
  if ($script:appUpdateDownloading -or $script:preInstallUpdateDeclined) {
    return $false
  }
  if ($null -eq $script:latestUpdateInfo -and (Get-Command Get-EmTroLyAppUpdateInfo -ErrorAction SilentlyContinue)) {
    try {
      $quickUpd = Get-EmTroLyAppUpdateInfo -PayloadRoot $PayloadRoot -CurrentVersion ([string]$appVersionObj.InstallerVersion)
      if ($quickUpd -and $quickUpd.Ok) {
        $script:latestUpdateInfo = $quickUpd
      }
    } catch { }
  }
  if ($script:latestUpdateInfo -and $script:latestUpdateInfo.HasUpdate) {
    $updNow = $script:latestUpdateInfo
    $askLatest = [System.Windows.MessageBox]::Show(
      $window,
      "Đã có phiên bản mới Em Trợ Lý v$($updNow.LatestVersion) trên GitHub (phiên bản đang mở: v$($updNow.CurrentVersion)) bao gồm các bản vá lỗi cài đặt mới nhất.`n`nBạn có muốn tự động tải về và nâng cấp lên bản mới nhất trước khi cài đặt để tránh lỗi cũ lặp lại không? (Khuyên dùng)",
      "Khuyến nghị cập nhật lên v$($updNow.LatestVersion) trước khi cài",
      [System.Windows.MessageBoxButton]::YesNo,
      [System.Windows.MessageBoxImage]::Information
    )
    if ($askLatest -eq [System.Windows.MessageBoxResult]::Yes) {
      if (-not $script:isManageMode) { Save-CurrentFormDraft }
      Start-AppSelfUpdate
      return $true
    }
    $script:preInstallUpdateDeclined = $true
  }
  return $false
}

function Start-ModularInstall([string[]]$SelectedList, [switch]$ForceReinstall) {
  if (-not $script:licenseVerified -and -not $SmokeTest) {
    Show-LicenseGate 'Vui lòng kích hoạt bản quyền trước khi cài đặt thành phần.'
    return
  }
  if ($script:installRunning) { return }
  $cleanSelected = @($SelectedList | Where-Object { $_ })
  if ($cleanSelected.Count -eq 0) {
    Show-Error 'Hãy tích chọn ít nhất 1 thành phần (hoặc bấm "Cài đặt" / "Cập nhật" trên dòng tương ứng).'
    return
  }

  $msNow = Update-ModularCards
  if ($cleanSelected.Count -eq 1 -and $cleanSelected[0] -eq 'openclaw' -and $msNow -and $msNow.OpenClawInstalled) {
    Start-ManageAction 'upgrade-openclaw' -Origin 'modular'
    return
  }
  if ('openclaw' -in $cleanSelected -and (Test-ShouldSelfUpdateBeforeInstall)) {
    return
  }

  if ('codex-extension' -in $cleanSelected -and 'antigravity-ide' -notin $cleanSelected -and $msNow -and (-not $msNow.AntigravityInstalled)) {
    $askIde = [System.Windows.MessageBox]::Show(
      $window,
      'Máy chưa có Antigravity IDE (Phần 2). Bạn có muốn tự động tải & cài Antigravity IDE trước rồi cài luôn Codex Extension không?',
      'Tự động cài kèm Antigravity IDE',
      [System.Windows.MessageBoxButton]::YesNo,
      [System.Windows.MessageBoxImage]::Question
    )
    if ($askIde -ne [System.Windows.MessageBoxResult]::Yes) { return }
    $cleanSelected = @('antigravity-ide') + $cleanSelected
  }

  $effectiveKey = if (-not [string]::IsNullOrWhiteSpace($apiKeyBox.Text)) {
    $apiKeyBox.Text.Trim()
  } elseif (-not [string]::IsNullOrWhiteSpace($script:sessionApiKeyFallback)) {
    $script:sessionApiKeyFallback.Trim()
  } elseif (Get-Command Get-EmTroLySavedLicenseKey -ErrorAction SilentlyContinue) {
    (Get-EmTroLySavedLicenseKey).Trim()
  } else { '' }

  if ([string]::IsNullOrWhiteSpace($effectiveKey)) {
    Show-LicenseGate 'Vui lòng nhập lại Khóa kích hoạt (Provider API Key) trên codex.anhlaptrinh.vn.'
    return
  }

  $chosenModel = if ($modModelBox -and $modModelBox.SelectedItem) { ([string]$modModelBox.SelectedItem).Trim() } else { ([string]$modelBox.SelectedItem).Trim() }
  if ([string]::IsNullOrWhiteSpace($chosenModel)) { $chosenModel = 'gpt-6.2-sol' }

  $wantOc = ('openclaw' -in $cleanSelected)
  $ocIsUpgrade = ($wantOc -and $msNow -and $msNow.OpenClawInstalled -and $msNow.PSObject.Properties['OpenClawNeedsUpgrade'] -and $msNow.OpenClawNeedsUpgrade)
  if ($wantOc -and -not $ocIsUpgrade) {
    if ($msNow -and $msNow.OpenClawInstalled) {
      $cleanSelected = @($cleanSelected | Where-Object { $_ -ne 'openclaw' })
      $wantOc = $false
      if ($cleanSelected.Count -eq 0) {
        Show-Info "Em Trợ Lý (OpenClaw) đã ở phiên bản mới nhất (v$($msNow.OpenClawInstalledVersion)) — không cần cài lại." 'Đã cài phiên bản mới nhất'
        return
      }
    } else {
      if (-not [string]::IsNullOrWhiteSpace($modTokenPwdBox.Password)) { $tokenBox.Text = $modTokenPwdBox.Password.Trim() }
      if (-not [string]::IsNullOrWhiteSpace($modOwnersBox.Text)) { $ownersBox.Text = $modOwnersBox.Text.Trim() }
      if (-not [string]::IsNullOrWhiteSpace($modGroupBox.Text)) { $groupBox.Text = $modGroupBox.Text.Trim() }
      if ([string]::IsNullOrWhiteSpace($apiKeyBox.Text)) { $apiKeyBox.Text = $effectiveKey }
      $zaloCheck.Checked = [bool]$modZaloCheck.IsChecked
      $fullAccessCheck.Checked = $true
      if (-not (Test-FormInputs -ForManageConfig $false)) { return }
      $modHasTg = (-not [string]::IsNullOrWhiteSpace($tokenBox.Text))
      $modExecScope = if (-not $modHasTg) {
        'trợ lý OpenClaw trên máy (Gateway Token mặc định: emtroly)'
      } elseif ([string]::IsNullOrWhiteSpace($groupBox.Text)) {
        'các Owner IDs đã chọn'
      } else {
        'các Owner IDs và nhóm Telegram đã chọn'
      }
      $ansExecMod = [System.Windows.MessageBox]::Show(
        $window,
        "Cài đặt Phần 4 (OpenClaw) sẽ cấp quyền Full Exec cho $modExecScope. Bạn xác nhận tin tưởng và tiếp tục?",
        'Xác nhận Full Exec cho OpenClaw',
        [System.Windows.MessageBoxButton]::YesNo,
        [System.Windows.MessageBoxImage]::Warning
      )
      if ($ansExecMod -ne [System.Windows.MessageBoxResult]::Yes) { return }
    }
  }

  $script:installRunning = $true
  $script:currentManageAction = ''
  $script:activeInstallOrigin = 'modular'
  $script:activeModularComponents = @($cleanSelected)
  $script:lastModularSelected = @($cleanSelected)
  $script:lastModularForceReinstall = [bool]$ForceReinstall
  Reset-ProgressVisualState
  Reset-ModularProgressVisualState -Components $cleanSelected
  $retryEditorPanel.Visibility = [System.Windows.Visibility]::Collapsed
  $statusText.Text = 'Đang khởi động cài đặt thành phần đã chọn (' + ($cleanSelected -join ', ') + ')...'
  $installProgressBar.IsIndeterminate = $true
  $progressPercentText.Text = 'Đang xử lý...'
  Set-NavActive 'modular'
  try { if ($viewModular) { $viewModular.ScrollToHome() } } catch { }

  try {
    $modSettings = [ordered]@{
      member             = 'emtroly'
      components         = $cleanSelected
      force_reinstall    = [bool]$ForceReinstall
      assistant_name     = if ([string]::IsNullOrWhiteSpace($assistantBox.Text)) { 'Em Trợ Lý' } else { $assistantBox.Text.Trim() }
      base_url           = 'https://codex.anhlaptrinh.vn/v1'
      model              = $chosenModel
      owner_ids          = $ownersBox.Text.Trim()
      group_id           = $groupBox.Text.Trim()
      gateway_port       = if ([string]::IsNullOrWhiteSpace($portBox.Text)) { '0' } else { $portBox.Text.Trim() }
      gateway_token      = 'emtroly'
      audience           = $audienceBox.Text.Trim()
      addressing         = $addressingBox.Text.Trim()
      style              = $styleBox.Text.Trim()
      accept_full_access = $wantOc
      configure_zalo     = [bool]$modZaloCheck.IsChecked
      skip_editor        = ('antigravity-ide' -notin $cleanSelected -and 'codex-extension' -notin $cleanSelected)
      qr_owner_id        = $qrOwnerBox.Text.Trim()
      telegram_token     = if ($wantOc) { $tokenBox.Text.Trim() } else { '' }
      ai_api_key         = $effectiveKey
    }

    $script:privateDir = Join-Path $env:TEMP ('openclaw-modular-' + [guid]::NewGuid().ToString('N'))
    New-CodexPrivateDirectory $script:privateDir
    $script:secretFile = Join-Path $script:privateDir 'settings.json'
    $script:safeLog = Join-Path $script:privateDir 'status.txt'
    [IO.File]::WriteAllText($script:secretFile, ($modSettings | ConvertTo-Json -Depth 8), (New-Object System.Text.UTF8Encoding($false)))

    $runner = Join-Path $PayloadRoot 'windows-installer\run-native-install.ps1'
    $shellPath = Join-Path $PSHOME 'powershell.exe'
    $compCsv = ($cleanSelected -join ',')
    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = $shellPath
    $startInfo.Arguments = '-NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' +
      $runner + '" -SettingsFile "' + $script:secretFile +
      '" -PayloadRoot "' + $PayloadRoot + '" -LogFile "' + $script:safeLog + '" -Components "' + $compCsv + '"'
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardInput = $true
    $script:runnerProcess = [Diagnostics.Process]::Start($startInfo)
    try { $script:runnerProcess.StandardInput.Close() } catch { }
    $script:runnerDeadline = (Get-Date).AddMinutes(90)
    $modTokenPwdBox.Clear()
    $installTimer.Start()
  } catch {
    Cleanup-Secret
    $script:installRunning = $false
    $script:activeInstallOrigin = ''
    $script:activeModularComponents = @()
    [void](Update-ModularCards)
    Set-Buttons
    Show-Error 'Không thể khởi động trình cài đặt từng phần. Hãy kiểm tra quyền thư mục tạm.'
  }
}

function Invoke-LicenseVerifyFlow([string]$CandidateKey, [bool]$IsStartupAuto = $false) {
  if ($script:licenseCheckRunning) { return }
  $keyToCheck = if (Get-Command Normalize-EmTroLyApiKey -ErrorAction SilentlyContinue) {
    Normalize-EmTroLyApiKey $CandidateKey
  } elseif ($null -ne $CandidateKey) {
    $CandidateKey.Trim()
  } else { '' }
  if ([string]::IsNullOrWhiteSpace($keyToCheck)) {
    $emptyMsg = if ($IsStartupAuto) { '' } else { 'Vui lòng nhập Khóa kích hoạt (Provider API Key) do Anh Lập Trình cấp.' }
    Show-LicenseGate $emptyMsg
    return
  }
  if (-not $IsStartupAuto -and $CandidateKey -cne $keyToCheck) {
    try { $licenseKeyBox.Text = $keyToCheck } catch { }
  }

  $script:licenseCheckRunning = $true
  $licenseGateOverlay.Visibility = [System.Windows.Visibility]::Visible
  $licenseCheckingBox.Visibility = [System.Windows.Visibility]::Collapsed
  $licenseInputBox.Visibility = [System.Windows.Visibility]::Visible
  $licenseActivateBtn.IsEnabled = $false
  $licenseActivateBtn.Content = 'Đang xác thực...'
  $licenseMsgBanner.Visibility = [System.Windows.Visibility]::Collapsed

  # Build a compact in-memory bootstrap with ONLY the license functions so the background runspace
  # never re-reads or AMSI-scans the 183 KB wizard-helpers.ps1 file on disk!
  $miniBootstrapParts = New-Object System.Collections.Generic.List[string]
  foreach ($fnName in @(
    'Set-EmTroLyTlsSecurityProtocol',
    'Remove-EmTroLyInvisibleChars',
    'Normalize-EmTroLyApiKey',
    'Set-EmTroLyPrivateFileAcl',
    'Test-EmTroLyPinnedLetsEncryptChain',
    'Resolve-EmTroLyPublicIpv4Fallback',
    'Invoke-EmTroLyDirectTlsModelsProbe',
    'Invoke-EmTroLyCurlModelsProbe',
    'Test-EmTroLyLicenseKey'
  )) {
    $fnCmd = Get-Command -Name $fnName -CommandType Function -ErrorAction SilentlyContinue
    if ($fnCmd -and $fnCmd.Definition) {
      [void]$miniBootstrapParts.Add("function $fnName {`n$($fnCmd.Definition)`n}")
    }
  }
  $miniBootstrapCode = ($miniBootstrapParts -join "`n`n")

  Start-AsyncUiTask -TimeoutMs 25000 -Params @{
    MiniBootstrap = $miniBootstrapCode
    HelperPath    = $wizardHelperPath
    Key           = $keyToCheck
  } -Work {
    param($MiniBootstrap, $HelperPath, $Key)
    $ProgressPreference = 'SilentlyContinue'
    if (-not [string]::IsNullOrWhiteSpace($MiniBootstrap)) {
      . ([ScriptBlock]::Create($MiniBootstrap))
    } elseif ($HelperPath -and (Test-Path -LiteralPath $HelperPath -PathType Leaf)) {
      . ([ScriptBlock]::Create([IO.File]::ReadAllText($HelperPath, [System.Text.Encoding]::UTF8)))
    }
    $chk = Test-EmTroLyLicenseKey -ApiKey $Key
    return [pscustomobject]@{ Result = $chk; Key = $Key }
  } -OnComplete {
    param($payload, $err)
    $script:licenseCheckRunning = $false
    if ($err -or -not $payload -or -not $payload.Result) {
      $errHint = if ($err -and $err.Exception -is [System.TimeoutException]) {
        'Máy chủ xác thực phản hồi quá lâu (nghẽn mạng hoặc Proxy hệ thống). Bạn hãy kiểm tra mạng/tắt VPN rồi bấm Kích hoạt lại.'
      } else {
        'Không thể kết nối máy chủ xác thực codex.anhlaptrinh.vn. Hãy kiểm tra mạng và thử lại.'
      }
      Show-LicenseGate $errHint
      return
    }
    $r = $payload.Result
    if ($r.Valid) {
      Unlock-LicenseGate $payload.Key
      return
    }
    Show-LicenseGate ([string]$r.Message)
  }
}

function Reset-ProgressVisualState {
  $progressCard.Background = New-Brush '#EFF6FF'
  $progressCard.BorderBrush = New-Brush '#BFDBFE'
  $progressPercentText.Foreground = New-Brush '#2563EB'
  $installProgressBar.Foreground = New-Brush '#2563EB'
  $installProgressBar.Background = New-Brush '#DBEAFE'
  if ($autoHealNoteBorder) { $autoHealNoteBorder.Visibility = [System.Windows.Visibility]::Visible }
  $installFailureActions.Visibility = [System.Windows.Visibility]::Collapsed
  $btnCopyErrorDetail.Content = 'Sao chép lỗi'
}

function Show-RichFailureDiagnostics([string]$SummaryMessage, [object]$DiagPayload = $null, [bool]$IsManageFailure = $false) {
  $progressCard.Background = New-Brush '#FEF2F2'
  $progressCard.BorderBrush = New-Brush '#FCA5A5'
  $installProgressBar.IsIndeterminate = $false
  $installProgressBar.Foreground = New-Brush '#DC2626'
  $installProgressBar.Background = New-Brush '#FEE2E2'
  if ([int]$installProgressBar.Value -lt 12) { $installProgressBar.Value = 25 }
  $progressPercentText.Text = 'Gặp sự cố'
  $progressPercentText.Foreground = New-Brush '#DC2626'

  $stageToStep = @{
    'input' = 1; 'provider' = 1; 'telegram' = 1; 'step1' = 1
    'codex-cli' = 2; 'editor' = 2; 'codex' = 2; 'step2' = 2
    'dependencies' = 3; 'step3' = 3
    'install' = 4; 'openclaw' = 4; 'command' = 4; 'step4' = 4
    'zalo-verify' = 5; 'zalo' = 5; 'telegram-menu' = 5; 'step5' = 5
  }
  $diagStageKey = if ($DiagPayload -and $DiagPayload.stage) { ([string]$DiagPayload.stage).Trim() } else { '' }
  $stepIdx = if ($diagStageKey -and $stageToStep.ContainsKey($diagStageKey)) {
    [int]$stageToStep[$diagStageKey]
  } else {
    [Math]::Max(1, [Math]::Min(5, [int]$script:lastActiveStepIndex))
  }
  $script:lastActiveStepIndex = $stepIdx
  if (-not $IsManageFailure) {
    $zaloSelectedNow = ($zaloCheck -and $zaloCheck.Checked)
    $editorSkippedNow = ($existingEditorCheck -and $existingEditorCheck.Checked)
    for ($s = 1; $s -le 5; $s++) {
      if ($s -lt $stepIdx) {
        if ($s -eq 2 -and $editorSkippedNow) { Set-ChecklistStep 2 'done' 'Đã cài Codex CLI' }
        else { Set-ChecklistStep $s 'done' }
      } elseif ($s -eq $stepIdx) {
        Set-ChecklistStep $s 'error' 'Gặp lỗi'
      } elseif ($s -eq 5 -and -not $zaloSelectedNow) {
        Set-ChecklistStep 5 'skipped'
      } else {
        Set-ChecklistStep $s 'pending'
      }
    }
  }

  $stageMap = @{
    'input' = 'Bước 1 · Kiểm tra thông tin đầu vào'
    'provider' = 'Bước 1 · Kết nối máy chủ AI (codex.anhlaptrinh.vn)'
    'telegram' = 'Bước 1 · Kiểm tra Telegram Bot Token'
    'codex-cli' = 'Bước 2 · Cài đặt ưu tiên Codex CLI'
    'editor' = 'Bước 2 · Cài Antigravity IDE & Codex Extension'
    'codex' = 'Bước 2 · Cài đặt ưu tiên Codex CLI & Extension'
    'dependencies' = 'Bước 3 · Chuẩn bị môi trường (Node.js, Python, FFmpeg)'
    'install' = 'Bước 4 · Cài đặt OpenClaw & Gateway'
    'openclaw' = 'Bước 4 · Cài đặt OpenClaw & Gateway'
    'command' = 'Bước 4 · Đăng ký lệnh openclaw vào PATH'
    'zalo-verify' = 'Bước 5 · Kích hoạt plugin Zalo & /zaloqr'
    'zalo' = 'Bước 5 · Cài đặt Zalo cá nhân & /zaloqr'
    'telegram-menu' = 'Bước 5 · Đồng bộ menu lệnh Telegram'
    'step1' = 'Bước 1 · Kiểm tra kết nối API & Bot Telegram'
    'step2' = 'Bước 2 · Cài Codex CLI & Antigravity IDE'
    'step3' = 'Bước 3 · Chuẩn bị môi trường (Node.js, Python, FFmpeg)'
    'step4' = 'Bước 4 · Cài OpenClaw & Gateway'
    'step5' = 'Bước 5 · Cài đặt Zalo cá nhân & /zaloqr'
    'auto-heal' = 'Tự động chẩn đoán & sửa lỗi (Codex CLI)'
    'reinstall-codex' = 'Cài / Sửa Antigravity IDE & Codex CLI'
    'install-zalo' = 'Cài / Đồng bộ Zalo cá nhân'
    'health-restart' = 'Khởi động lại & kiểm tra Gateway'
    'upgrade-openclaw' = 'Nâng cấp Em Trợ Lý (OpenClaw)'
    'update-config' = 'Cập nhật cấu hình nhanh'
    'uninstall-instance' = 'Gỡ Em Trợ Lý để cài lại'
    'factory-reset' = 'Reset cài lại từ đầu (như máy mới)'
  }

  $stageRaw = if ($DiagPayload -and $DiagPayload.stage) { [string]$DiagPayload.stage } elseif ($IsManageFailure) { 'auto-heal' } else { "Bước $stepIdx" }
  $stageFriendly = if ($stageMap.ContainsKey($stageRaw)) { $stageMap[$stageRaw] } else { $stageRaw }
  $codeRaw = if ($DiagPayload -and $DiagPayload.code) { [string]$DiagPayload.code } else { '' }
  $timeRaw = if ($DiagPayload -and $DiagPayload.timestamp) { [string]$DiagPayload.timestamp } else { (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') }
  $primaryErrRaw = if ($DiagPayload -and $DiagPayload.PSObject.Properties['primaryInstallerError'] -and $DiagPayload.primaryInstallerError) { [string]$DiagPayload.primaryInstallerError } else { '' }
  $healSum = if ($DiagPayload -and $DiagPayload.autoHealSummary) { [string]$DiagPayload.autoHealSummary } else { '' }
  $healErrRaw = if ($DiagPayload -and $DiagPayload.PSObject.Properties['autoHealError'] -and $DiagPayload.autoHealError) { [string]$DiagPayload.autoHealError } else { '' }
  $techRaw = if ($DiagPayload -and $DiagPayload.technicalDetail) { [string]$DiagPayload.technicalDetail } else { '' }

  $errorStepText.Text = $stageFriendly

  $activeSecrets = @()
  foreach ($candSec in @($tokenBox.Text, $apiKeyBox.Text, $script:sessionApiKeyFallback)) {
    if (-not [string]::IsNullOrWhiteSpace($candSec)) { $activeSecrets += $candSec.Trim() }
  }
  if (Get-Command Get-EmTroLySavedLicenseKey -ErrorAction SilentlyContinue) {
    try { $savedK = Get-EmTroLySavedLicenseKey; if ($savedK) { $activeSecrets += $savedK } } catch { }
  }
  $scrubText = {
    param([string]$T)
    if (Get-Command Remove-SensitiveStrings -ErrorAction SilentlyContinue) {
      return (Remove-SensitiveStrings -Text $T -Secrets $activeSecrets)
    }
    return $T
  }

  $safeSummary = & $scrubText $SummaryMessage
  $safePrimaryErr = & $scrubText $primaryErrRaw
  $safeHealSum = & $scrubText $healSum
  $safeHealErr = & $scrubText $healErrRaw
  $safeTechRaw = & $scrubText $techRaw
  $errorSummaryHeading.Text = $safeSummary

  $lines = New-Object System.Collections.Generic.List[string]
  [void]$lines.Add("Thời điểm ghi nhận : $timeRaw")
  [void]$lines.Add("Hạng mục thực hiện : $stageFriendly")
  if ($codeRaw) { [void]$lines.Add("Mã chẩn đoán       : $codeRaw") }
  [void]$lines.Add("Tóm tắt thông báo  : $safeSummary")
  if ($safePrimaryErr) {
    [void]$lines.Add("Primary installer error   : $safePrimaryErr")
  }
  if ($safeHealSum) {
    [void]$lines.Add('')
    [void]$lines.Add("--- Ghi chú từ Codex tự sửa lỗi ---")
    [void]$lines.Add($safeHealSum)
  }
  if ($safeHealErr) {
    [void]$lines.Add('')
    [void]$lines.Add("--- Auto-Heal diagnostic error ---")
    [void]$lines.Add($safeHealErr)
  }
  if ($safeTechRaw) {
    [void]$lines.Add('')
    [void]$lines.Add("--- Nhật ký kỹ thuật chi tiết (đã ẩn mã bí mật) ---")
    [void]$lines.Add($safeTechRaw)
  }

  $fullReport = & $scrubText ($lines -join "`r`n")
  $script:lastInstallErrorDetail = "$safeSummary`n$safeTechRaw".Trim()
  $script:lastFullErrorReport = $fullReport
  $errorDetailBox.Text = $fullReport
  if ($autoHealNoteBorder) { $autoHealNoteBorder.Visibility = [System.Windows.Visibility]::Collapsed }
  $installFailureActions.Visibility = [System.Windows.Visibility]::Visible
  $btnBackToSetup.Visibility = if ($script:isManageMode) { [System.Windows.Visibility]::Collapsed } else { [System.Windows.Visibility]::Visible }

  # Mirror full diagnostic log & ready-to-run prompt into Công cụ Codex CLI view so user also sees it immediately if they open Codex CLI!
  $codexOutputBox.Text = "=== CHI TIẾT LỖI GẦN NHẤT TRÊN GIAO DIỆN ===`r`n`r`n$fullReport`r`n`r`n(Bấm nút `"Thực hiện bằng Codex`" phía trên nếu bạn muốn giao yêu cầu tùy chỉnh cho Codex CLI xử lý trực tiếp.)"
  if ([string]::IsNullOrWhiteSpace($codexPromptBox.Text)) {
    $codexPromptBox.Text = "Hãy kiểm tra và khắc phục sự cố sau trên máy giúp tôi ($stageFriendly - mã: $codeRaw): $safeSummary"
  }
}

function Start-ManageAction([string]$ActionName, [string]$ErrorDetail = '', [string]$Origin = '') {
  if (-not $script:licenseVerified -and -not $SmokeTest -and $ActionName -ne 'factory-reset') {
    Show-LicenseGate 'Vui lòng kích hoạt bản quyền trước khi thực hiện thao tác.'
    return
  }
  if ($script:installRunning) { return }
  if ($ActionName -eq 'update-config') {
    $stChkCfg = Get-EmTroLyInstalledState
    if (-not ($stChkCfg.PSObject.Properties['HasNativeConfig'] -and $stChkCfg.HasNativeConfig)) {
      Show-Info "Máy đang ở chế độ 'Đã Cài Em Trợ Lý' (giữ nguyên cấu hình trợ lý cài sẵn trên máy).`n`nNếu muốn thiết lập Bot Telegram mới bằng bộ cài này, hãy bấm nút '← Cài đặt mới' ở góc trên màn Tổng quan." 'Đang dùng trợ lý cài sẵn'
      return
    }
    if (-not (Test-FormInputs -ForManageConfig $true)) { return }
  }
  if ($ActionName -eq 'install-zalo') {
    $stChkZalo = Get-EmTroLyInstalledState
    if (-not ($stChkZalo.PSObject.Properties['HasNativeConfig'] -and $stChkZalo.HasNativeConfig)) {
      Show-Info "Máy đang ở chế độ 'Đã Cài Em Trợ Lý'. Bạn có thể nhắn trực tiếp lệnh /zaloqr vào Bot Telegram đã cài sẵn để lấy mã QR Zalo, hoặc bấm '← Cài đặt mới' trên màn Tổng quan nếu muốn cài mới trọn gói." 'Đang dùng trợ lý cài sẵn'
      return
    }
    if ([string]::IsNullOrWhiteSpace($qrOwnerBox.Text) -and $ownersBox.Text.Trim()) {
      $qrOwnerBox.Text = (($ownersBox.Text -split ',')[0]).Trim()
    }
  }

  $script:currentManageAction = $ActionName
  $script:activeInstallOrigin = if ($Origin) { $Origin } else { 'manage' }
  $script:installRunning = $true
  Reset-ProgressVisualState
  $retryEditorPanel.Visibility = [System.Windows.Visibility]::Collapsed
  $statusText.Text = 'Đang chuẩn bị thực hiện thao tác...'
  $installProgressBar.IsIndeterminate = $true
  $progressPercentText.Text = 'Đang xử lý...'
  if ($script:activeInstallOrigin -eq 'modular') {
    if ($script:activeModularComponents.Count -eq 0) {
      $script:activeModularComponents = if ($script:lastModularSelected.Count -gt 0) { @($script:lastModularSelected) } else { @('openclaw') }
    }
    Reset-ModularProgressVisualState -Components $script:activeModularComponents
    if ($modProgressBar) { $modProgressBar.IsIndeterminate = ($ActionName -eq 'auto-heal') }
    if ($modProgressPercentText -and $ActionName -eq 'auto-heal') { $modProgressPercentText.Text = 'Đang xử lý...' }
    Set-NavActive 'modular'
    try { if ($viewModular) { $viewModular.ScrollToHome() } } catch { }
  } else {
    Set-NavActive 'progress'
  }

  try {
    $script:privateDir = Join-Path $env:TEMP ('openclaw-manage-' + [guid]::NewGuid().ToString('N'))
    New-CodexPrivateDirectory $script:privateDir
    $script:secretFile = Join-Path $script:privateDir 'manage-request.json'
    $script:safeLog = Join-Path $script:privateDir 'status.txt'
    $workerCopy = Join-Path $script:privateDir 'manage-worker.ps1'
    $workerSrc = [IO.File]::ReadAllText($manageHelperPath, [System.Text.Encoding]::UTF8)
    [IO.File]::WriteAllText($workerCopy, $workerSrc, (New-Object System.Text.UTF8Encoding($true)))

    $effectiveApiKey = if (-not [string]::IsNullOrWhiteSpace($apiKeyBox.Text)) {
      $apiKeyBox.Text.Trim()
    } elseif (-not [string]::IsNullOrWhiteSpace($retryKeyPwdBox.Password)) {
      $retryKeyPwdBox.Password.Trim()
    } else {
      $script:sessionApiKeyFallback
    }

    $payloadObj = [ordered]@{
      action         = $ActionName
      assistant_name = $assistantBox.Text.Trim()
      base_url       = $baseUrlBox.Text.Trim().TrimEnd('/')
      model          = ([string]$modelBox.SelectedItem).Trim()
      owner_ids      = $ownersBox.Text.Trim()
      group_id       = $groupBox.Text.Trim()
      gateway_port   = $portBox.Text.Trim()
      gateway_token  = 'emtroly'
      audience       = $audienceBox.Text.Trim()
      addressing     = $addressingBox.Text.Trim()
      style          = $styleBox.Text.Trim()
      qr_owner_id    = $qrOwnerBox.Text.Trim()
      telegram_token = $tokenBox.Text.Trim()
      ai_api_key     = $effectiveApiKey
      error_detail   = $ErrorDetail
    }
    [IO.File]::WriteAllText($script:secretFile, ($payloadObj | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding($false)))

    $shellPath = Join-Path $PSHOME 'powershell.exe'
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $shellPath
    $psi.Arguments = '-NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' +
      $workerCopy + '" -RunManageWorker -WorkerRequestFile "' + $script:secretFile +
      '" -WorkerPayloadRoot "' + $PayloadRoot + '" -WorkerLogFile "' + $script:safeLog + '"'
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardInput = $true
    $script:runnerProcess = [Diagnostics.Process]::Start($psi)
    try { $script:runnerProcess.StandardInput.Close() } catch { }
    $script:runnerDeadline = (Get-Date).AddMinutes(45)
    if (-not [string]::IsNullOrWhiteSpace($apiKeyBox.Text)) {
      $script:sessionApiKeyFallback = $apiKeyBox.Text.Trim()
    }
    if ($ActionName -eq 'update-config' -and -not $SmokeTest) {
      Save-CurrentFormDraft -PreserveExistingSecrets
    }
    $tokenBox.Clear()
    $apiKeyBox.Clear()
    $installTimer.Start()
  } catch {
    Cleanup-Secret
    $script:currentManageAction = ''
    $script:installRunning = $false
    Set-Buttons
    Show-Error 'Không thể khởi động tác vụ cập nhật. Hãy kiểm tra quyền thư mục tạm.'
  }
}

function Set-SetupComboMode([string]$Mode) {
  if ($Mode -eq 'installed') {
    Enter-InstalledEmTroLyMode
    return
  }
  $script:setupMode = if ($Mode -eq 'dev3') { 'dev3' } else { 'full' }
  if ($script:isManageMode) { return }
  $isFull = ($script:setupMode -eq 'full')
  if ($setupComboCard) { $setupComboCard.Visibility = [System.Windows.Visibility]::Visible }
  if ($comboFullOption) {
    $comboFullOption.Background = New-Brush $(if ($isFull) { '#EFF6FF' } else { '#FFFFFF' })
    $comboFullOption.BorderBrush = New-Brush $(if ($isFull) { '#2563EB' } else { '#E2E8F0' })
    $comboFullOption.BorderThickness = New-Object System.Windows.Thickness($(if ($isFull) { 1.5 } else { 1 }))
  }
  if ($comboDevOption) {
    $comboDevOption.Background = New-Brush $(if (-not $isFull) { '#EFF6FF' } else { '#FFFFFF' })
    $comboDevOption.BorderBrush = New-Brush $(if (-not $isFull) { '#2563EB' } else { '#E2E8F0' })
    $comboDevOption.BorderThickness = New-Object System.Windows.Thickness($(if (-not $isFull) { 1.5 } else { 1 }))
  }
  if ($comboInstalledOption) {
    $comboInstalledOption.Background = New-Brush '#F0FDF4'
    $comboInstalledOption.BorderBrush = New-Brush '#34D399'
    $comboInstalledOption.BorderThickness = New-Object System.Windows.Thickness(1.5)
  }
  if ($comboInstalledDot) {
    $comboInstalledDot.Text = '○ '
    $comboInstalledDot.Foreground = New-Brush '#059669'
  }
  if ($comboFullDot) {
    $comboFullDot.Text = if ($isFull) { '● ' } else { '○ ' }
    $comboFullDot.Foreground = New-Brush $(if ($isFull) { '#2563EB' } else { '#64748B' })
  }
  if ($comboDevDot) {
    $comboDevDot.Text = if (-not $isFull) { '● ' } else { '○ ' }
    $comboDevDot.Foreground = New-Brush $(if (-not $isFull) { '#2563EB' } else { '#64748B' })
  }
  if ($comboDevReadyBanner) {
    $comboDevReadyBanner.Visibility = if ($isFull) { [System.Windows.Visibility]::Collapsed } else { [System.Windows.Visibility]::Visible }
  }
  if ($setupTelegramCard) {
    $setupTelegramCard.Visibility = if ($isFull) { [System.Windows.Visibility]::Visible } else { [System.Windows.Visibility]::Collapsed }
  }
  if ($setupQuickChecksGrid) {
    $setupQuickChecksGrid.Visibility = if ($isFull) { [System.Windows.Visibility]::Visible } else { [System.Windows.Visibility]::Collapsed }
  }
  if ($installOptionsCard) {
    $installOptionsCard.Visibility = if ($isFull) { [System.Windows.Visibility]::Visible } else { [System.Windows.Visibility]::Collapsed }
  }
  if ($advancedExpander -and $advancedExpander.Parent -is [System.Windows.UIElement]) {
    $advancedExpander.Parent.Visibility = if ($isFull) { [System.Windows.Visibility]::Visible } else { [System.Windows.Visibility]::Collapsed }
  }
  if ($setupLicenseAutoNote) {
    $hasKeyNow = (-not [string]::IsNullOrWhiteSpace($apiKeyBox.Text)) -or (-not [string]::IsNullOrWhiteSpace($script:sessionApiKeyFallback))
    $setupLicenseAutoNote.Visibility = if ($hasKeyNow) { [System.Windows.Visibility]::Visible } else { [System.Windows.Visibility]::Collapsed }
  }
  Set-Buttons
}

function Show-EmTroLySkillPackSummary([string]$PackId, [string]$PackTitle = '') {
  $details = if (Get-Command Get-EmTroLySkillPackDetails -ErrorAction SilentlyContinue) {
    Get-EmTroLySkillPackDetails -PackId $PackId -PayloadRoot $PayloadRoot
  } else { $null }
  if (-not $details) {
    Show-Info 'Không đọc được danh sách chi tiết gói kỹ năng.' 'Kho Skill'
    return
  }
  $previewList = @($details.Skills | Select-Object -First 18) -join ', '
  if ($details.SkillCount -gt 18) {
    $previewList += ", ... (+$($details.SkillCount - 18) kỹ năng khác)"
  }
  $titleTxt = if ($PackTitle) { $PackTitle } else { $details.Name }
  $msg = "$($details.Description)`n`n• Tổng số kỹ năng sạch trong gói: $($details.SkillCount) kỹ năng`n• Nơi đồng bộ tự động: Em Trợ Lý (workspace/skills), Codex CLI (.codex/skills) & Antigravity IDE (.agents/skills)`n`nDanh sách tiêu biểu:`n$previewList"
  Show-Info $msg $titleTxt
}

function Apply-EmTroLySkillPackUi([string]$PackId, [string]$DisplayName = '') {
  if ([string]::IsNullOrWhiteSpace($PackId)) { return }
  try {
    $res = Invoke-EmTroLySkillPack -PackId $PackId -PayloadRoot $PayloadRoot
    $script:storeCatalogCache = $null
    if ($script:currentView -in @('store', 'skills')) {
      Update-StoreView
    }
    $targetNames = New-Object System.Collections.Generic.List[string]
    if ($res.Targets) {
      if ($res.Targets.PSObject.Properties['openclaw'] -or ($res.Targets -is [System.Collections.IDictionary] -and $res.Targets.Contains('openclaw'))) {
        [void]$targetNames.Add('Em Trợ Lý (Telegram/Zalo)')
      }
      [void]$targetNames.Add('Codex CLI')
      [void]$targetNames.Add('Antigravity IDE')
    }
    $destSummary = if ($targetNames.Count -gt 0) { ($targetNames -join ', ') } else { 'máy của bạn' }
    $packTitle = if ($DisplayName) { $DisplayName } else { $res.Name }
    Show-Info "✓ Đã áp dụng thành công $($res.SkillCount) kỹ năng từ '$packTitle' vào:`n• $destSummary`n`nTrợ lý có thể sử dụng ngay lập tức mà không cần khởi động lại máy!" 'Đã áp dụng Kho Skill'
  } catch {
    Show-Error "Không thể áp dụng gói kỹ năng '$PackId': $($_.Exception.Message)"
  }
}

function Sync-EmTroLySkillsFromGitHubUi {
  if ($script:installRunning -or $script:retryEditor) { return }
  $prevLabel = if ($storeSyncGitHubBtn) { [string]$storeSyncGitHubBtn.Content } else { '' }
  try {
    if ($storeSyncGitHubBtn) {
      $storeSyncGitHubBtn.IsEnabled = $false
      $storeSyncGitHubBtn.Content = 'Đang tải từ GitHub...'
    }
    [System.Windows.Forms.Application]::DoEvents()
    $res = Sync-EmTroLySkillsFromGitHub -PayloadRoot $PayloadRoot
    $script:storeCatalogCache = $null
    if ($script:currentView -eq 'skills') {
      Set-NavActive 'skills'
    } elseif ($script:currentView -eq 'store') {
      Update-StoreView
    }
    $newNote = if ($res.NewDiscoveredSkills -and @($res.NewDiscoveredSkills).Count -gt 0) {
      $sampleNew = @($res.NewDiscoveredSkills | Select-Object -First 10) -join ', '
      "`n• Kỹ năng mới tinh vừa bổ sung từ GitHub ($(@($res.NewDiscoveredSkills).Count)): $sampleNew"
    } else {
      ''
    }
    Show-Info "✓ Đã kéo bản mới nhất từ GitHub ($($res.Repo)) thành công!`n`n• Kỹ năng tải từ GitHub: $($res.FetchedCustomerSkills) kỹ năng sạch`n• Tổng kỹ năng đang kích hoạt: $($res.AppliedSkillCount) kỹ năng$newNote`n• Đã đồng bộ vào: Em Trợ Lý (Telegram/Zalo), Codex CLI & Antigravity IDE!" 'Cập nhật Kho Skill từ GitHub thành công'
  } catch {
    Show-Error "Không thể cập nhật Kho Skill từ GitHub (kiểm tra kết nối mạng rồi thử lại):`n$($_.Exception.Message)"
  } finally {
    if ($storeSyncGitHubBtn) {
      $storeSyncGitHubBtn.Content = if ($prevLabel) { $prevLabel } else { '↻ Cập nhật Skill từ GitHub' }
      $storeSyncGitHubBtn.IsEnabled = $true
    }
  }
}

function Invoke-StoreAppAction($App, [switch]$ForceReinstall) {
  if (-not $App) { return }
  if ($script:installRunning -or $script:retryEditor) { return }
  $actType = [string]$App.ActionType

  if ($actType -eq 'skill-pack') {
    $packId = if ($App.PSObject.Properties['SkillPackId'] -and $App.SkillPackId) { [string]$App.SkillPackId } else { [string]$App.Id }
    if ($App.Installed -and -not $ForceReinstall) {
      Show-EmTroLySkillPackSummary -PackId $packId -PackTitle ([string]$App.Name)
      return
    }
    Apply-EmTroLySkillPackUi -PackId $packId -DisplayName ([string]$App.Name)
    return
  }

  if ([string]$App.Id -in @('video-factory-ai', 'mc-video', 'openmontage-video', 'higgsfield-video-mcp', 'beatapi-video-mcp')) {
    Show-StoreVideoConfig $App -ForceReinstall:$ForceReinstall
    return
  }

  if ($actType -eq 'coming_soon') {
    $infoMsg = if ($App.Note) { $App.Note } else { "Ứng dụng '$($App.Name)' đang được chuẩn bị cho bản cập nhật tiếp theo." }
    Show-Info $infoMsg "$($App.Name) · Sắp ra mắt"
    return
  }

  if ($App.Installed -and -not $ForceReinstall) {
    if ($App.OpenView -in @('store-env', 'social-publisher')) {
      Show-StoreAppEnvEditor $App
      return
    }
    if ($App.OpenView -and $App.OpenView -notin @('store-env', 'social-publisher')) {
      Set-NavActive ([string]$App.OpenView)
      return
    }
    if ($actType -eq 'zalo-plugin') {
      Start-ZaloQrLoginSession
      return
    }
    if ($App.LaunchShortcut) {
      $desk = [Environment]::GetFolderPath('Desktop')
      $lnk = if ($desk) { Join-Path $desk ([string]$App.LaunchShortcut) } else { '' }
      if ($lnk -and (Test-Path -LiteralPath $lnk -PathType Leaf)) {
        try { Start-Process -FilePath $lnk | Out-Null; return } catch { }
      }
      if ([string]$App.Id -eq 'antigravity-suite') {
        $msLaunch = Get-EmTroLyModularStatus
        if ($msLaunch -and $msLaunch.AntigravityPath) {
          foreach ($exeRel in @('Antigravity IDE.exe', 'Antigravity.exe')) {
            $exeCand = Join-Path $msLaunch.AntigravityPath $exeRel
            if (Test-Path -LiteralPath $exeCand -PathType Leaf) {
              try { Start-Process -FilePath $exeCand -WorkingDirectory $msLaunch.AntigravityPath | Out-Null; return } catch { }
            }
          }
        }
      }
    }
    if ($App.LaunchUrl) {
      try { Start-Process -FilePath ([string]$App.LaunchUrl) | Out-Null; return } catch { }
    }
  }

  if ($actType -eq 'modular') {
    $comps = @($App.Components | Where-Object { $_ })
    if ($comps.Count -gt 0) {
      Start-ModularInstall $comps -ForceReinstall:$ForceReinstall
    }
    return
  }

  if ($actType -eq 'zalo-plugin') {
    $stNow = Get-EmTroLyInstalledState
    if (-not $stNow.OpenClawInstalled) {
      Show-Info 'Zalo cá nhân chạy cùng Em Trợ Lý. Hãy cài đặt Em Trợ Lý ở mục Cài đặt nhanh trước nhé.' 'Cần cài Em Trợ Lý trước'
      Set-NavActive 'home'
      return
    }
    Start-ManageAction 'install-zalo'
    return
  }

  if ($actType -eq 'script' -and $App.InstallScript) {
    $scriptPath = Join-Path $PayloadRoot ([string]$App.InstallScript)
    if (-not (Test-Path -LiteralPath $scriptPath -PathType Leaf)) {
      Show-Error "Không tìm thấy tệp cài đặt mở rộng: $($App.InstallScript)"
      return
    }
    if ($script:storeScriptRunning) {
      Show-Info 'Một ứng dụng mở rộng đang được cài đặt/cập nhật. Vui lòng đợi ít giây rồi thử lại.' 'Đang xử lý'
      return
    }
    $supportsGitHubUpdate = ([string]$App.Id -in @('mc-video', 'openmontage-video', 'social-auto-publisher', 'fanpage-auto-reply')) -or (-not [string]::IsNullOrWhiteSpace([string]$App.UpdateSourceRepo))
    if ([string]$App.Id -eq 'fanpage-auto-reply' -and $App.Installed -and -not $ForceReinstall) {
      Show-StoreAppEnvEditor $App
      return
    }
    $isOpenOnly = ([string]$App.Id -in @('openmontage-video') -and $App.Installed -and -not $ForceReinstall)
    $psExe = Join-Path $PSHOME 'powershell.exe'
    $scriptArgs = @('-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden', '-File', $scriptPath)
    if ($supportsGitHubUpdate -and $ForceReinstall) {
      $scriptArgs += '-Update'
    } elseif ($isOpenOnly) {
      $scriptArgs += '-OpenOnly'
    }
    $expandedPath = Get-EmTroLyToolchainExpandedPath
    if ($isOpenOnly) {
      try {
        $prevPathOpen = $env:Path
        try {
          $env:Path = $expandedPath
          Start-Process -FilePath $psExe -ArgumentList $scriptArgs -WindowStyle Hidden | Out-Null
        } finally { $env:Path = $prevPathOpen }
        Show-Info "Đã mở $($App.Name)." $App.Name
      } catch {
        Show-Error "Không thể mở $($App.Name): $($_.Exception.Message)"
      }
      return
    }

    $actionText = if ($supportsGitHubUpdate -and $ForceReinstall) { 'cập nhật' } else { 'cài đặt' }
    $isStoreUpdate = [bool]($supportsGitHubUpdate -and $ForceReinstall)
    $appNameSnap = [string]$App.Name
    $appIdSnap = [string]$App.Id
    $appObjSnap = $App
    $script:storeScriptRunning = $true
    $footerHintText.Text = if ($appIdSnap -eq 'mc-video') {
      "⟳ Đang $actionText $appNameSnap & bộ khẩu hình Ditto (lần đầu tải ~2.2 GB model khẩu hình, vui lòng giữ kết nối mạng)..."
    } else {
      "⟳ Đang $actionText $appNameSnap (tự động cấu hình môi trường & nạp Gateway)..."
    }
    Start-AsyncUiTask -Params @{
      PsExe        = $psExe
      ScriptArgs   = $scriptArgs
      WorkDir      = (Split-Path -Parent $scriptPath)
      ExpandedPath = $expandedPath
      HelperPath   = $wizardHelperPath
      AppId        = $appIdSnap
      AppName      = $appNameSnap
      IsUpdate     = $isStoreUpdate
    } -Work {
      param($PsExe, $ScriptArgs, $WorkDir, $ExpandedPath, $HelperPath, $AppId, $AppName, $IsUpdate)
      $psi = New-Object System.Diagnostics.ProcessStartInfo
      $psi.FileName = $PsExe
      $quoted = @($ScriptArgs | ForEach-Object {
        $s = [string]$_
        if ($s -match '[\s"]') { '"' + $s.Replace('"', '\"') + '"' } else { $s }
      })
      $psi.Arguments = ($quoted -join ' ')
      $psi.WorkingDirectory = $WorkDir
      $psi.UseShellExecute = $false
      $psi.CreateNoWindow = $true
      $psi.RedirectStandardOutput = $true
      $psi.RedirectStandardError = $true
      $psi.EnvironmentVariables['PATH'] = $ExpandedPath
      $psi.EnvironmentVariables['PYTHONUTF8'] = '1'
      $psi.EnvironmentVariables['EMTROLY_CALLER_SENDS_TG_NOTICE'] = '1'
      try {
        $psi.StandardOutputEncoding = [Text.Encoding]::UTF8
        $psi.StandardErrorEncoding = [Text.Encoding]::UTF8
      } catch { }
      $p = [Diagnostics.Process]::Start($psi)
      $outTask = $p.StandardOutput.ReadToEndAsync()
      $errTask = $p.StandardError.ReadToEndAsync()
      if (-not $p.WaitForExit(3600000)) {
        try { $p.Kill() } catch { }
        return [pscustomobject]@{ ExitCode = 124; Stdout = ''; Stderr = 'Quá thời gian chờ cài đặt (60 phút).' }
      }
      $outTxt = try { $outTask.GetAwaiter().GetResult() } catch { '' }
      $errTxt = try { $errTask.GetAwaiter().GetResult() } catch { '' }
      $ec = $p.ExitCode
      try { $p.Dispose() } catch { }
      if ($ec -eq 0 -and $HelperPath -and (Test-Path -LiteralPath $HelperPath -PathType Leaf)) {
        try {
          . ([ScriptBlock]::Create([IO.File]::ReadAllText($HelperPath, [System.Text.Encoding]::UTF8)))
          if (Get-Command -Name 'Send-EmTroLyTelegramOwnerNotice' -ErrorAction Ignore) {
            [void](Send-EmTroLyTelegramOwnerNotice -TargetType 'app' -AppId ([string]$AppId) -AppName ([string]$AppName) -IsUpdate:([bool]$IsUpdate))
          }
        } catch { }
      }
      return [pscustomobject]@{ ExitCode = $ec; Stdout = $outTxt; Stderr = $errTxt }
    } -OnComplete {
      param($res, $err)
      $script:storeScriptRunning = $false
      Update-StoreView
      Set-Buttons
      if ($err) {
        Show-Error "Lỗi khi $actionText ${appNameSnap}:`n$($err.Exception.Message)"
        return
      }
      if (-not $res -or $res.ExitCode -ne 0) {
        $detail = if ($res -and $res.Stderr -and $res.Stderr.Trim()) { $res.Stderr.Trim() } elseif ($res -and $res.Stdout -and $res.Stdout.Trim()) { $res.Stdout.Trim() } else { "Mã thoát: $($res.ExitCode)" }
        if ($detail.Length -gt 700) { $detail = $detail.Substring($detail.Length - 700) }
        Show-Error "Không thể hoàn tất $actionText ${appNameSnap}:`n`n$detail"
        return
      }
      if ([string]$appObjSnap.OpenView -in @('store-env', 'social-publisher') -and -not $ForceReinstall) {
        Show-Info "✓ Đã $actionText hoàn tất $appNameSnap!`n`nTiếp theo bạn có thể điền khóa kết nối (.env) cho các kênh muốn sử dụng." "$appNameSnap · Hoàn tất"
        Show-StoreAppEnvEditor $appObjSnap
      } else {
        Show-Info "✓ Đã $actionText hoàn tất $appNameSnap! Trạng thái trên Kho ứng dụng đã tự động cập nhật." "$appNameSnap · Hoàn tất"
      }
    }
    return
  }

  if ($actType -eq 'url' -and $App.LaunchUrl) {
    try { Start-Process -FilePath ([string]$App.LaunchUrl) | Out-Null } catch { }
  }
}

function Update-StoreView([switch]$SkipReload) {
  if (-not $storeAppsGrid) { return }
  if (-not $SkipReload -or -not $script:storeCatalogCache) {
    if (Get-Command Get-EmTroLyAppCatalog -ErrorAction SilentlyContinue) {
      $script:storeCatalogCache = Get-EmTroLyAppCatalog -PayloadRoot $PayloadRoot
    }
  }
  $catData = $script:storeCatalogCache
  if (-not $catData) { return }

  # Render Category Filter Pills
  if ($storeFilterPanel) {
    $storeFilterPanel.Children.Clear()
    $allApps = @($catData.Apps)
    $instCount = @($allApps | Where-Object { $_.Installed }).Count
    foreach ($cat in @($catData.Categories)) {
      $catId = [string]$cat.id
      $catLbl = [string]$cat.label
      if ($catId -eq 'all') { $catLbl = "$catLbl ($($allApps.Count))" }
      elseif ($catId -eq 'installed') { $catLbl = "$catLbl ($instCount)" }
      $isSel = ($script:storeCategory -eq $catId)

      $chipBtn = New-Object System.Windows.Controls.Button
      $chipBtn.Content = $catLbl
      $chipBtn.Tag = $catId
      $chipBtn.FontFamily = New-Object System.Windows.Media.FontFamily($uiFontFamily)
      $chipBtn.FontSize = 12
      $chipBtn.FontWeight = [System.Windows.FontWeights]::SemiBold
      $chipBtn.Height = 30
      $chipBtn.Padding = New-Object System.Windows.Thickness(10, 0, 10, 0)
      $chipBtn.Margin = New-Object System.Windows.Thickness(0, 0, 6, 0)
      $chipBtn.Cursor = [System.Windows.Input.Cursors]::Hand
      $chipBtn.Style = if ($isSel) { $window.FindResource('PrimaryBtn') } else { $window.FindResource('SecondaryBtn') }
      $chipBtn.Add_Click({
        param($sender, $e)
        $script:storeCategory = [string]$sender.Tag
        Update-StoreView -SkipReload
      })
      [void]$storeFilterPanel.Children.Add($chipBtn)
    }
  }

  # Render Combo Banner (Dynamic per active category: Kho Skill vs Kho ung dung)
  $matchedCombo = if ($script:storeCategory -eq 'skills') {
    @($catData.Combos | Where-Object { $_.Category -eq 'skills' } | Select-Object -First 1)
  } else {
    @($catData.Combos | Where-Object { $_.Category -ne 'skills' } | Select-Object -First 1)
  }
  $firstCombo = if ($matchedCombo.Count -gt 0) { $matchedCombo } else { @($catData.Combos | Select-Object -First 1) }
  if ($storeComboBanner) {
    if ($firstCombo.Count -gt 0) {
      $cb = $firstCombo[0]
      $script:activeStoreCombo = $cb
      $storeComboBanner.Visibility = [System.Windows.Visibility]::Visible
      $storeComboTitle.Text = $cb.Name
      if ($storeComboBadge) { $storeComboBadge.Text = if ($cb.Badge) { $cb.Badge } else { 'GÓI GỘP' } }
      $storeComboDesc.Text = $cb.Description
      $doneLabel = if ([string]$cb.ActionType -eq 'skill-pack') { '✓ Đã áp dụng trọn bộ' } else { '✓ Đã cài cả gói' }
      $storeComboBtn.Content = if ($cb.Installed) { $doneLabel } else { $cb.ButtonLabel }
    } else {
      $script:activeStoreCombo = $null
      $storeComboBanner.Visibility = [System.Windows.Visibility]::Collapsed
    }
  }

  # Render 2-Column App Cards
  $storeAppsGrid.Children.Clear()
  $query = if ($storeSearchBox -and $storeSearchBox.Text) { $storeSearchBox.Text.Trim().ToLowerInvariant() } else { '' }
  $shown = 0

  foreach ($app in @($catData.Apps)) {
    if ($script:storeCategory -eq 'installed' -and -not $app.Installed) { continue }
    elseif ($script:storeCategory -notin @('all', 'installed') -and $app.Category -ne $script:storeCategory) { continue }
    if ($query.Length -gt 0) {
      $hay = ("$($app.Name) $($app.Description) $($app.Category)").ToLowerInvariant()
      if (-not $hay.Contains($query)) { continue }
    }

    $card = New-Object System.Windows.Controls.Border
    $card.Style = $window.FindResource('CardBorder')
    $card.Padding = New-Object System.Windows.Thickness(16, 13, 16, 13)
    $card.Margin = if (($shown % 2) -eq 0) { New-Object System.Windows.Thickness(0, 0, 6, 10) } else { New-Object System.Windows.Thickness(6, 0, 0, 10) }

    $g = New-Object System.Windows.Controls.Grid
    $c0 = New-Object System.Windows.Controls.ColumnDefinition; $c0.Width = New-Object System.Windows.GridLength(48)
    $c1 = New-Object System.Windows.Controls.ColumnDefinition; $c1.Width = New-Object System.Windows.GridLength(1, [System.Windows.GridUnitType]::Star)
    [void]$g.ColumnDefinitions.Add($c0); [void]$g.ColumnDefinitions.Add($c1)
    $r0 = New-Object System.Windows.Controls.RowDefinition; $r0.Height = [System.Windows.GridLength]::Auto
    $r1 = New-Object System.Windows.Controls.RowDefinition; $r1.Height = [System.Windows.GridLength]::Auto
    [void]$g.RowDefinitions.Add($r0); [void]$g.RowDefinitions.Add($r1)

    $icoBox = New-Object System.Windows.Controls.Border
    $icoBox.Width = 38; $icoBox.Height = 38
    $icoBox.CornerRadius = New-Object System.Windows.CornerRadius(10)
    $icoBox.Background = New-Brush $app.IconBg
    $icoBox.HorizontalAlignment = [System.Windows.HorizontalAlignment]::Left
    $icoBox.VerticalAlignment = [System.Windows.VerticalAlignment]::Top
    $icoBox.Margin = New-Object System.Windows.Thickness(0, 2, 0, 0)
    try {
      $p = New-Object System.Windows.Shapes.Path
      $p.Data = [System.Windows.Media.Geometry]::Parse($app.IconPath)
      $p.Stroke = New-Brush $app.IconFg
      $p.StrokeThickness = 1.9
      $p.Width = 18; $p.Height = 18
      $p.Stretch = [System.Windows.Media.Stretch]::Uniform
      $p.HorizontalAlignment = [System.Windows.HorizontalAlignment]::Center
      $p.VerticalAlignment = [System.Windows.VerticalAlignment]::Center
      $icoBox.Child = $p
    } catch { }
    [System.Windows.Controls.Grid]::SetColumn($icoBox, 0)
    [System.Windows.Controls.Grid]::SetRowSpan($icoBox, 2)
    [void]$g.Children.Add($icoBox)

    $textCol = New-Object System.Windows.Controls.StackPanel
    $textCol.VerticalAlignment = [System.Windows.VerticalAlignment]::Top

    $titleRow = New-Object System.Windows.Controls.WrapPanel
    $titleRow.Orientation = [System.Windows.Controls.Orientation]::Horizontal
    $titleTb = New-Object System.Windows.Controls.TextBlock
    $titleTb.Text = $app.Name
    $titleTb.FontFamily = New-Object System.Windows.Media.FontFamily($uiFontFamily)
    $titleTb.FontSize = 13.5
    $titleTb.FontWeight = [System.Windows.FontWeights]::Bold
    $titleTb.Foreground = New-Brush '#0F172A'
    [void]$titleRow.Children.Add($titleTb)

    if ($app.Installed) {
      $instTb = New-Object System.Windows.Controls.TextBlock
      $instTb.Text = if ($app.ActionType -eq 'skill-pack') { ' · Đã áp dụng' } else { ' · Đã cài' }
      $instTb.FontFamily = New-Object System.Windows.Media.FontFamily($uiFontFamily)
      $instTb.FontSize = 11.5
      $instTb.FontWeight = [System.Windows.FontWeights]::SemiBold
      $instTb.Foreground = New-Brush '#059669'
      $instTb.VerticalAlignment = [System.Windows.VerticalAlignment]::Center
      [void]$titleRow.Children.Add($instTb)
    } elseif ($app.Badge) {
      $bWrap = New-Object System.Windows.Controls.Border
      $bWrap.Background = New-Brush '#FEF3C7'
      $bWrap.CornerRadius = New-Object System.Windows.CornerRadius(5)
      $bWrap.Padding = New-Object System.Windows.Thickness(5, 1, 5, 1)
      $bWrap.Margin = New-Object System.Windows.Thickness(6, 0, 0, 0)
      $bWrap.VerticalAlignment = [System.Windows.VerticalAlignment]::Center
      $bTxt = New-Object System.Windows.Controls.TextBlock
      $bTxt.Text = $app.Badge
      $bTxt.FontFamily = New-Object System.Windows.Media.FontFamily($uiFontFamily)
      $bTxt.FontSize = 9
      $bTxt.FontWeight = [System.Windows.FontWeights]::Bold
      $bTxt.Foreground = New-Brush '#B45309'
      $bWrap.Child = $bTxt
      [void]$titleRow.Children.Add($bWrap)
    }
    $keyCnt = if ($app.PSObject.Properties['ConfiguredKeyCount']) { [int]$app.ConfiguredKeyCount } else { 0 }
    $urlCnt = if ($app.PSObject.Properties['ConfiguredUrlCount']) { [int]$app.ConfiguredUrlCount } else { 0 }
    if ($keyCnt -gt 0) {
      $kWrap = New-Object System.Windows.Controls.Border
      $kWrap.Background = New-Brush '#ECFDF5'
      $kWrap.CornerRadius = New-Object System.Windows.CornerRadius(5)
      $kWrap.Padding = New-Object System.Windows.Thickness(6, 1, 6, 1)
      $kWrap.Margin = New-Object System.Windows.Thickness(6, 0, 0, 0)
      $kWrap.VerticalAlignment = [System.Windows.VerticalAlignment]::Center
      $kTxt = New-Object System.Windows.Controls.TextBlock
      $kTxt.Text = "$keyCnt/6 Key"
      $kTxt.FontFamily = New-Object System.Windows.Media.FontFamily($uiFontFamily)
      $kTxt.FontSize = 9.5
      $kTxt.FontWeight = [System.Windows.FontWeights]::Bold
      $kTxt.Foreground = New-Brush '#047857'
      $kWrap.Child = $kTxt
      [void]$titleRow.Children.Add($kWrap)
    }
    if ($urlCnt -gt 0) {
      $uWrap = New-Object System.Windows.Controls.Border
      $uWrap.Background = New-Brush '#EFF6FF'
      $uWrap.CornerRadius = New-Object System.Windows.CornerRadius(5)
      $uWrap.Padding = New-Object System.Windows.Thickness(6, 1, 6, 1)
      $uWrap.Margin = New-Object System.Windows.Thickness(5, 0, 0, 0)
      $uWrap.VerticalAlignment = [System.Windows.VerticalAlignment]::Center
      $uTxt = New-Object System.Windows.Controls.TextBlock
      $uTxt.Text = "$urlCnt/6 URL"
      $uTxt.FontFamily = New-Object System.Windows.Media.FontFamily($uiFontFamily)
      $uTxt.FontSize = 9.5
      $uTxt.FontWeight = [System.Windows.FontWeights]::Bold
      $uTxt.Foreground = New-Brush '#1D4ED8'
      $uWrap.Child = $uTxt
      [void]$titleRow.Children.Add($uWrap)
    }
    [void]$textCol.Children.Add($titleRow)

    $descTb = New-Object System.Windows.Controls.TextBlock
    $descTb.Text = $app.Description
    $descTb.FontFamily = New-Object System.Windows.Media.FontFamily($uiFontFamily)
    $descTb.FontSize = 12
    $descTb.Foreground = New-Brush '#64748B'
    $descTb.TextWrapping = [System.Windows.TextWrapping]::Wrap
    $descTb.Margin = New-Object System.Windows.Thickness(0, 2, 0, 0)
    [void]$textCol.Children.Add($descTb)
    [System.Windows.Controls.Grid]::SetColumn($textCol, 1)
    [System.Windows.Controls.Grid]::SetRow($textCol, 0)
    [void]$g.Children.Add($textCol)

    $actPanel = New-Object System.Windows.Controls.WrapPanel
    $actPanel.Orientation = [System.Windows.Controls.Orientation]::Horizontal
    $actPanel.HorizontalAlignment = [System.Windows.HorizontalAlignment]::Right
    $actPanel.Margin = New-Object System.Windows.Thickness(0, 10, 0, 0)

    if ($app.Installed) {
      if ([string]$app.Id -in @('video-factory-ai', 'mc-video', 'openmontage-video')) {
        $studioBtn = New-Object System.Windows.Controls.Button
        $studioBtn.Style = $window.FindResource('SecondaryBtn')
        $studioBtn.Content = switch ([string]$app.Id) {
          'mc-video'          { 'Mở Bàn Dựng' }
          'openmontage-video' { 'Mở Studio' }
          default             { 'Mở Xưởng' }
        }
        $studioBtn.Height = 30
        $studioBtn.Padding = New-Object System.Windows.Thickness(12, 0, 12, 0)
        $studioBtn.FontSize = 12
        $studioBtn.Margin = New-Object System.Windows.Thickness(0, 0, 6, 4)
        $studioBtn.ToolTip = 'Mở giao diện dựng video trực tiếp trên máy'
        $studioBtn.Tag = [string]$app.Id
        $studioBtn.Add_Click({ param($s, $e) Open-StoreVideoStudio ([string]$s.Tag) })
        [void]$actPanel.Children.Add($studioBtn)
      }
      $openBtn = New-Object System.Windows.Controls.Button
      $openBtn.Style = $window.FindResource('SecondaryBtn')
      $openBtn.Content = if ([string]$app.Id -in @('video-factory-ai', 'mc-video', 'openmontage-video', 'higgsfield-video-mcp', 'beatapi-video-mcp')) { 'Cấu hình' } elseif ($app.ActionType -eq 'skill-pack') { 'Xem kỹ năng' } else { 'Mở' }
      $openBtn.Height = 30
      $openBtn.Padding = New-Object System.Windows.Thickness(12, 0, 12, 0)
      $openBtn.FontSize = 12
      $openBtn.Margin = New-Object System.Windows.Thickness(0, 0, 6, 4)
      $openBtn.Tag = $app
      $openBtn.Add_Click({ param($s, $e) Invoke-StoreAppAction $s.Tag })
      [void]$actPanel.Children.Add($openBtn)

      $reBtn = New-Object System.Windows.Controls.Button
      $reBtn.Style = $window.FindResource('SoftAccentBtn')
      $hasGitHubUpdate = ([string]$app.Id -in @('mc-video', 'openmontage-video')) -or (-not [string]::IsNullOrWhiteSpace([string]$app.UpdateSourceRepo))
      $reBtn.Content = if ($app.ActionType -eq 'skill-pack') { '↻ Đồng bộ lại' } elseif ($hasGitHubUpdate) { 'Cập nhật từ GitHub' } else { 'Cập nhật' }
      $reBtn.Height = 30
      $reBtn.Padding = New-Object System.Windows.Thickness(10, 0, 10, 0)
      $reBtn.FontSize = 12
      $reBtn.Margin = New-Object System.Windows.Thickness(0, 0, $(if ($app.ActionType -eq 'skill-pack') { 0 } else { 6 }), 4)
      $reBtn.ToolTip = 'Cập nhật / Đồng bộ riêng mục này'
      $reBtn.Tag = $app
      $reBtn.Add_Click({ param($s, $e) Invoke-StoreAppAction $s.Tag -ForceReinstall })
      [void]$actPanel.Children.Add($reBtn)
    } else {
      if ($app.ActionType -eq 'skill-pack') {
        $previewBtn = New-Object System.Windows.Controls.Button
        $previewBtn.Style = $window.FindResource('SecondaryBtn')
        $previewBtn.Content = 'Xem kỹ năng'
        $previewBtn.Height = 30
        $previewBtn.Padding = New-Object System.Windows.Thickness(11, 0, 11, 0)
        $previewBtn.FontSize = 12
        $previewBtn.Margin = New-Object System.Windows.Thickness(0, 0, 6, 4)
        $previewBtn.Tag = $app
        $previewBtn.Add_Click({
          param($s, $e)
          $a = $s.Tag
          $pidPreview = if ($a.SkillPackId) { [string]$a.SkillPackId } else { [string]$a.Id }
          Show-EmTroLySkillPackSummary -PackId $pidPreview -PackTitle ([string]$a.Name)
        })
        [void]$actPanel.Children.Add($previewBtn)
      }
      $instBtn = New-Object System.Windows.Controls.Button
      $instBtn.Height = 30
      $instBtn.Padding = New-Object System.Windows.Thickness(14, 0, 14, 0)
      $instBtn.FontSize = 12
      $instBtn.Margin = New-Object System.Windows.Thickness(0, 0, $(if ($app.ActionType -eq 'skill-pack') { 0 } else { 6 }), 4)
      $instBtn.Tag = $app
      if ($app.ActionType -eq 'coming_soon') {
        $instBtn.Style = $window.FindResource('SecondaryBtn')
        $instBtn.Content = 'Chi tiết'
      } elseif ($app.ActionType -eq 'skill-pack') {
        $instBtn.Style = if ([string]$app.Id -eq 'skill-pack-all-customer') { $window.FindResource('PrimaryBtn') } else { $window.FindResource('SoftAccentBtn') }
        $instBtn.Content = '⚡ Áp dụng ngay'
      } else {
        $instBtn.Style = $window.FindResource('SoftAccentBtn')
        $instBtn.Content = 'Cài đặt'
      }
      $instBtn.Add_Click({ param($s, $e) Invoke-StoreAppAction $s.Tag })
      [void]$actPanel.Children.Add($instBtn)
    }

    if ($app.ActionType -ne 'skill-pack') {
      $envBtn = New-Object System.Windows.Controls.Button
      $envBtn.Style = $window.FindResource('SecondaryBtn')
      $envBtn.Content = if ($keyCnt -gt 0 -or $urlCnt -gt 0) { 'API Key & URL' } else { 'API Key & URL (.env)' }
      $envBtn.Height = 30
      $envBtn.Padding = New-Object System.Windows.Thickness(10, 0, 10, 0)
      $envBtn.FontSize = 12
      $envBtn.Margin = New-Object System.Windows.Thickness(0, 0, 0, 4)
      $envBtn.ToolTip = "Cài đặt & cập nhật 6 API Key + 6 Base URL vào .env ($($app.EnvPath))"
      $envBtn.Tag = $app
      $envBtn.Add_Click({ param($s, $e) Show-StoreAppEnvEditor $s.Tag })
      [void]$actPanel.Children.Add($envBtn)
    }

    [System.Windows.Controls.Grid]::SetColumn($actPanel, 1)
    [System.Windows.Controls.Grid]::SetRow($actPanel, 1)
    [void]$g.Children.Add($actPanel)

    $card.Child = $g
    [void]$storeAppsGrid.Children.Add($card)
    $shown++
  }

  if ($storeEmptyText) {
    $storeEmptyText.Visibility = if ($shown -eq 0) { [System.Windows.Visibility]::Visible } else { [System.Windows.Visibility]::Collapsed }
  }
}

function Start-Install {
  if (-not $script:licenseVerified -and -not $SmokeTest) {
    Show-LicenseGate 'Vui lòng kích hoạt bản quyền trước khi bắt đầu cài đặt.'
    return
  }
  if ($script:currentView -eq 'skills' -and -not $script:retryEditor) {
    Apply-EmTroLySkillPackUi -PackId 'skill-pack-all-customer' -DisplayName 'Trọn Bộ Kho Skill Khách Hàng'
    return
  }
  if ($script:currentView -eq 'home' -and -not $script:isManageMode -and -not $script:retryEditor -and $script:setupMode -eq 'dev3') {
    Start-ModularInstall @('codex-cli', 'antigravity-ide', 'codex-extension')
    return
  }
  if ($script:currentView -eq 'modular' -and -not $script:retryEditor) {
    $modPick = Get-ModularCheckedState
    if ($modPick.Picked.Count -eq 1 -and $modPick.Picked[0] -eq 'openclaw' -and $script:lastModularStatus -and $script:lastModularStatus.OpenClawInstalled) {
      Start-ManageAction 'upgrade-openclaw' -Origin 'modular'
      return
    }
    Start-ModularInstall $modPick.Picked -ForceReinstall:$modPick.AllAlreadyInstalled
    return
  }
  if ($script:isManageMode -and -not $script:retryEditor) {
    if ($script:currentView -eq 'home') {
      Set-NavActive 'config'
      return
    }
    Start-ManageAction 'update-config'
    return
  }

  if ($script:retryEditor) {
    if ([string]::IsNullOrWhiteSpace($retryKeyPwdBox.Password)) {
      Show-Error 'Hãy nhập Khóa API để tiếp tục cài đặt Antigravity & Codex.'
      return
    }
  } else {
    if (Test-ShouldSelfUpdateBeforeInstall) { return }
    if (-not $SmokeTest) { Save-CurrentFormDraft }
    if (-not (Test-FormInputs -ForManageConfig $false)) { return }
    if (-not $SmokeTest) { Save-CurrentFormDraft }
    $hasTgSetup = (-not [string]::IsNullOrWhiteSpace($tokenBox.Text))
    $execScopeMsg = if (-not $hasTgSetup) {
      'Trợ lý OpenClaw trên máy (Gateway Token mặc định: emtroly) sẽ được cấp quyền đọc, sửa tệp và chạy lệnh. Bạn xác nhận tiếp tục?'
    } elseif ([string]::IsNullOrWhiteSpace($groupBox.Text)) {
      'Các Owner IDs đã chọn có thể yêu cầu đọc, sửa tệp và chạy lệnh trên máy. Bạn có tin tưởng họ?'
    } else {
      'Các Owner IDs và thành viên trong nhóm Telegram đã chọn có thể yêu cầu đọc, sửa tệp và chạy lệnh trên máy. Bạn có tin tưởng họ?'
    }
    $ansExec = [System.Windows.MessageBox]::Show($window, $execScopeMsg, 'Xác nhận Full Exec', [System.Windows.MessageBoxButton]::YesNo, [System.Windows.MessageBoxImage]::Warning)
    if ($ansExec -ne [System.Windows.MessageBoxResult]::Yes) { return }
    if ($zaloCheck.Checked) {
      $zaloConfirmMsg = if ($hasTgSetup) {
        'Zalo dùng danh sách cho phép. Sau khi cài xong, Owner nhắn /zaloqr trong Telegram riêng của bot (hoặc bấm Quét QR Zalo trên màn hình) để quét mã QR. Bạn đồng ý?'
      } else {
        'Đã chọn cài Zalo cá nhân. Sau khi cài xong, bạn có thể bấm "Quét QR Zalo" ngay trên màn hình phần mềm Em Trợ Lý để đăng nhập. Bạn đồng ý?'
      }
      $ansZalo = [System.Windows.MessageBox]::Show($window, $zaloConfirmMsg, 'Xác nhận cài Zalo', [System.Windows.MessageBoxButton]::YesNo, [System.Windows.MessageBoxImage]::Question)
      if ($ansZalo -ne [System.Windows.MessageBoxResult]::Yes) { return }
    }
  }

  $script:activeInstallOrigin = 'full'
  $script:activeModularComponents = @()
  $script:installRunning = $true
  Reset-ProgressVisualState
  $statusText.Text = 'Đang kiểm tra thông tin cài đặt...'
  Update-ProgressFromStatus $statusText.Text
  Set-NavActive 'progress'

  try {
    $settings = if ($script:retryEditor) {
      @{ ai_api_key = $retryKeyPwdBox.Password.Trim() }
    } else {
      [ordered]@{
        member = 'emtroly'
        assistant_name = $assistantBox.Text.Trim()
        base_url = $baseUrlBox.Text.Trim().TrimEnd('/')
        model = ([string]$modelBox.SelectedItem).Trim()
        owner_ids = $ownersBox.Text.Trim()
        group_id = $groupBox.Text.Trim()
        gateway_port = $portBox.Text.Trim()
        gateway_token = 'emtroly'
        audience = $audienceBox.Text.Trim()
        addressing = $addressingBox.Text.Trim()
        style = $styleBox.Text.Trim()
        accept_full_access = [bool]$fullAccessCheck.Checked
        configure_zalo = [bool]$zaloCheck.Checked
        skip_editor = [bool]$existingEditorCheck.Checked
        qr_owner_id = $qrOwnerBox.Text.Trim()
        telegram_token = $tokenBox.Text
        ai_api_key = $apiKeyBox.Text
      }
    }

    $script:privateDir = Join-Path $env:TEMP ('openclaw-member-' + [guid]::NewGuid().ToString('N'))
    New-CodexPrivateDirectory $script:privateDir
    $script:secretFile = Join-Path $script:privateDir 'settings.json'
    $script:safeLog = Join-Path $script:privateDir 'status.txt'
    [IO.File]::WriteAllText($script:secretFile, ($settings | ConvertTo-Json -Depth 8), (New-Object System.Text.UTF8Encoding($false)))

    $runner = Join-Path $PayloadRoot 'windows-installer\run-native-install.ps1'
    $shellPath = Join-Path $PSHOME 'powershell.exe'
    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = $shellPath
    $startInfo.Arguments = '-NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' +
      $runner + '" -SettingsFile "' + $script:secretFile +
      '" -PayloadRoot "' + $PayloadRoot + '" -LogFile "' + $script:safeLog + '"'
    if ($script:retryEditor) { $startInfo.Arguments += ' -EditorOnly' }
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardInput = $true
    $script:runnerProcess = [Diagnostics.Process]::Start($startInfo)
    try { $script:runnerProcess.StandardInput.Close() } catch { }
    $script:runnerDeadline = (Get-Date).AddMinutes(90)

    if (-not [string]::IsNullOrWhiteSpace($apiKeyBox.Text)) {
      $script:sessionApiKeyFallback = $apiKeyBox.Text.Trim()
      if (-not $script:retryEditor -and -not $settings.skip_editor) {
        $retryKeyPwdBox.Password = $apiKeyBox.Text.Trim()
      }
    }
    $installTimer.Start()
  } catch {
    Cleanup-Secret
    $script:installRunning = $false
    Set-Buttons
    Show-Error 'Không thể khởi động bộ cài đặt. Hãy kiểm tra quyền ghi vào thư mục tạm.'
  }
}

function Read-WizardSharedUtf8File([string]$FilePath) {
  if ([string]::IsNullOrWhiteSpace($FilePath) -or -not (Test-Path -LiteralPath $FilePath -PathType Leaf)) {
    return ''
  }
  if (Get-Command -Name 'Read-EmTroLySharedUtf8File' -ErrorAction Ignore) {
    return (Read-EmTroLySharedUtf8File -Path $FilePath)
  }
  for ($attempt = 1; $attempt -le 5; $attempt++) {
    $fs = $null
    $sr = $null
    try {
      $share = [System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete
      $fs = New-Object System.IO.FileStream($FilePath, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, $share)
      $sr = New-Object System.IO.StreamReader($fs, [System.Text.Encoding]::UTF8, $true)
      return $sr.ReadToEnd()
    } catch {
      if ($attempt -lt 5) { Start-Sleep -Milliseconds 20 }
    } finally {
      if ($null -ne $sr) { try { $sr.Dispose() } catch { } }
      elseif ($null -ne $fs) { try { $fs.Dispose() } catch { } }
    }
  }
  return ''
}

$installTimer = New-Object System.Windows.Threading.DispatcherTimer
$installTimer.Interval = [TimeSpan]::FromMilliseconds(700)
$installTimer.Add_Tick({
  if (-not $script:installRunning) { return }
  if ([string]::IsNullOrWhiteSpace($coreReadyText.Text) -and (Test-Path -LiteralPath $pending -PathType Leaf)) {
    $coreReadyText.Visibility = [System.Windows.Visibility]::Visible
    $coreReadyText.Text = if ($zaloCheck.Checked) {
      '✓ Em Trợ Lý & Zalo đã sẵn sàng. Đang tiếp tục cài Antigravity & Codex CLI...'
    } else {
      '✓ Em Trợ Lý đã sẵn sàng. Đang tiếp tục cài Antigravity & Codex CLI...'
    }
  }
  if ($script:safeLog -and (Test-Path -LiteralPath $script:safeLog -PathType Leaf)) {
    try {
      $msg = Read-WizardSharedUtf8File $script:safeLog
      if ($msg) {
        if ($msg -match '^Đang tải (Codex Extension|Antigravity IDE)' -and $msg -notmatch '\d+%') {
          try {
            $isVsix = ($Matches[1] -eq 'Codex Extension')
            $filePat = if ($isVsix) { 'codex.vsix*' } else { 'antigravity-ide-setup.exe*' }
            $estTotal = if ($isVsix) { 389000000L } else { 199000000L }
            $cand = @(Get-ChildItem -Path (Join-Path $env:TEMP 'emtroly-editor-*') -Filter $filePat -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1)
            if ($cand.Count -gt 0 -and $cand[0].Length -gt 0) {
              $mbNow = [Math]::Round($cand[0].Length / 1MB, 1)
              $mbTot = [Math]::Round($estTotal / 1MB, 0)
              $pNow = [Math]::Min(99, [int][Math]::Floor(($cand[0].Length * 100.0) / $estTotal))
              $labelName = if ($isVsix) { 'Codex Extension' } else { 'Antigravity IDE' }
              $msg = "Đang tải $labelName... $pNow% ($mbNow / ~$mbTot MB)"
            }
          } catch { }
        }
        $statusText.Text = $msg
        if ($script:activeInstallOrigin -eq 'modular') {
          Update-ModularProgressFromStatus $msg
        } else {
          Update-ProgressFromStatus $msg
        }
      }
    } catch { }
  }
  if ($script:runnerProcess -and -not $script:runnerProcess.HasExited -and (Get-Date) -ge $script:runnerDeadline) {
    Stop-ActiveRunner 'Hết thời gian chờ cài đặt. Dữ liệu đã tạo vẫn được giữ an toàn.'
    return
  }
  if ($script:runnerProcess -and $script:runnerProcess.HasExited) {
    $installTimer.Stop()
    $code = $script:runnerProcess.ExitCode
    $script:runnerProcess.Dispose()
    $script:runnerProcess = $null
    if ($script:safeLog -and (Test-Path -LiteralPath $script:safeLog -PathType Leaf)) {
      try {
        $finalMsg = Read-WizardSharedUtf8File $script:safeLog
        if ($finalMsg) { $statusText.Text = $finalMsg }
      } catch { }
    }
    $diagPayload = $null
    if ($script:safeLog -and (Test-Path -LiteralPath "$($script:safeLog).diag.json" -PathType Leaf)) {
      try {
        $diagRaw = Read-WizardSharedUtf8File "$($script:safeLog).diag.json"
        if ($diagRaw) { $diagPayload = $diagRaw | ConvertFrom-Json }
      } catch { }
    }
    $detail = $statusText.Text
    if ($code -eq 0 -and -not $detail.StartsWith('Hoàn tất:')) { $code = 1 }
    $wasManage = $script:currentManageAction
    $wasOrigin = $script:activeInstallOrigin
    $script:currentManageAction = ''
    $script:activeInstallOrigin = ''
    Cleanup-Secret
    $script:installRunning = $false
    $installProgressBar.IsIndeterminate = $false
    if ($modProgressBar) { $modProgressBar.IsIndeterminate = $false }

    if ($wasManage) {
      if ($code -eq 0) {
        $script:resultCode = 0
        Reset-ProgressVisualState
        $installProgressBar.Value = 100
        $progressPercentText.Text = '100%'
        if ($wasOrigin -eq 'modular' -and $wasManage -notin @('factory-reset', 'uninstall-instance')) {
          $script:activeModularComponents = @()
          Apply-ManageModeUI
          [void](Update-CodexAvailability)
          [void](Update-ModularCards)
          if ($modProgressCard) {
            $modProgressCard.Background = New-Brush '#ECFDF5'
            $modProgressCard.BorderBrush = New-Brush '#A7F3D0'
            $modProgressCard.Visibility = [System.Windows.Visibility]::Visible
          }
          if ($modActiveCompPill) {
            $modActiveCompPill.Background = New-Brush '#D1FAE5'
            $modActiveCompPill.BorderBrush = New-Brush '#A7F3D0'
          }
          if ($modActiveCompText) {
            $modActiveCompText.Foreground = New-Brush '#065F46'
            $modActiveCompText.Text = '✓ Hoàn tất'
          }
          if ($modProgressBar) {
            $modProgressBar.Value = 100
            $modProgressBar.Foreground = New-Brush '#059669'
            $modProgressBar.Background = New-Brush '#D1FAE5'
          }
          if ($modProgressPercentText) {
            $modProgressPercentText.Foreground = New-Brush '#059669'
            $modProgressPercentText.Text = '100%'
          }
          if ($modProgressStatusText) { $modProgressStatusText.Text = $detail }
          if ($modProgressSubText) { $modProgressSubText.Text = 'Hoàn tất thành công ngay trên tab Cài từng phần!' }
          if ($modFailureActions) { $modFailureActions.Visibility = [System.Windows.Visibility]::Collapsed }
          if ($wasManage -eq 'upgrade-openclaw') {
            $ocDoneInfo = if (Get-Command Get-EmTroLyOpenClawVersionInfo -ErrorAction SilentlyContinue) { Get-EmTroLyOpenClawVersionInfo -PayloadRoot $PayloadRoot } else { $null }
            if ($ocDoneInfo -and $ocDoneInfo.TargetVersion -and (Get-Command Set-EmTroLyOpenClawAutoUpgradeAttempted -ErrorAction SilentlyContinue)) {
              [void](Set-EmTroLyOpenClawAutoUpgradeAttempted -TargetVersion ([string]$ocDoneInfo.TargetVersion) -Status 'completed')
            }
            if (Get-Command Sync-OpenClawUpdateUiIndicators -ErrorAction SilentlyContinue) { Sync-OpenClawUpdateUiIndicators }
          }
          Set-NavActive 'modular'
          Show-Info $detail 'Thực hiện thành công'
          return
        }
        if ($wasManage -eq 'factory-reset') {
          if (Get-Command Clear-EmTroLyAssumedInstalled -ErrorAction SilentlyContinue) { Clear-EmTroLyAssumedInstalled }
          $script:isManageMode = $false
          $script:installCompleted = $false
          $script:retryEditor = $false
          $script:zaloConnectedState = $false
          $script:zaloInstalledState = $false
          $script:licenseVerified = $false
          $script:licenseCanDismiss = $false
          $script:sessionApiKeyFallback = ''
          $script:storeCatalogCache = $null
          $script:gatewayDashboardUrl = ''
          Clear-SavedDraftAction
          $apiKeyBox.Clear()
          $retryKeyPwdBox.Clear()
          $licenseKeyBox.Clear()
          if ($modTokenPwdBox) { $modTokenPwdBox.Clear() }
          if ($modOwnersBox) { $modOwnersBox.Text = '' }
          if ($modGroupBox) { $modGroupBox.Text = '' }
          if ($modTgStatusNote) { $modTgStatusNote.Visibility = [System.Windows.Visibility]::Collapsed; $modTgStatusNote.Text = '' }
          if ($modProgressCard) { $modProgressCard.Visibility = [System.Windows.Visibility]::Collapsed }
          if ($modFailureActions) { $modFailureActions.Visibility = [System.Windows.Visibility]::Collapsed }
          $script:activeModularComponents = @()
          $script:lastModularSelected = @()
          $manageEditBanner.Visibility = [System.Windows.Visibility]::Collapsed
          $savedDraftBanner.Visibility = [System.Windows.Visibility]::Collapsed
          $liveCheckBanner.Visibility = [System.Windows.Visibility]::Collapsed
          $coreReadyText.Visibility = [System.Windows.Visibility]::Collapsed
          $coreReadyText.Text = ''
          $retryEditorPanel.Visibility = [System.Windows.Visibility]::Collapsed
          if ($setupComboCard) { $setupComboCard.Visibility = [System.Windows.Visibility]::Visible }
          if ($setupZaloBox) { $setupZaloBox.Visibility = [System.Windows.Visibility]::Visible }
          if ($setupExtraExpander) { $setupExtraExpander.IsExpanded = $false }
          $installOptionsCard.Visibility = [System.Windows.Visibility]::Visible
          $tokenFieldLabel.Text = 'Telegram Bot Token (tạo qua @BotFather)'
          $apiKeyFieldLabel.Text = 'Provider API Key (dùng chung cho Em Trợ Lý & Codex CLI)'
          for ($sIdx = 1; $sIdx -le 5; $sIdx++) { Set-ChecklistStep $sIdx 'pending' }
          $installProgressBar.Value = 0
          $progressPercentText.Text = '0%'
          $statusText.Text = 'Mọi thứ đã sẵn sàng. Bấm Cài đặt trọn gói A–Z để bắt đầu.'
          $codexDirBox.Text = Get-CodexDefaultWorkspace
          $codexOutputBox.Text = $codexGuideText
          $codexPromptBox.Clear()
          Set-SetupComboMode 'full'
          [void](Update-CodexAvailability)
          [void](Update-ModularCards)
          Set-NavActive 'home'
          if (-not $SmokeTest) {
            Show-Info $detail 'Đã reset cài lại từ đầu'
            Show-LicenseGate ''
            [void]$licensePwdBox.Focus()
          }
          return
        }
        if ($wasManage -eq 'uninstall-instance') {
          if (Get-Command Clear-EmTroLyAssumedInstalled -ErrorAction SilentlyContinue) { Clear-EmTroLyAssumedInstalled }
          $script:isManageMode = $false
          $script:installCompleted = $false
          $script:zaloConnectedState = $false
          $script:zaloInstalledState = $false
          $manageEditBanner.Visibility = [System.Windows.Visibility]::Collapsed
          if ($setupComboCard) { $setupComboCard.Visibility = [System.Windows.Visibility]::Visible }
          if ($setupZaloBox) { $setupZaloBox.Visibility = [System.Windows.Visibility]::Visible }
          if ($setupExtraExpander) { $setupExtraExpander.IsExpanded = $false }
          $installOptionsCard.Visibility = [System.Windows.Visibility]::Visible
          $tokenFieldLabel.Text = 'Telegram Bot Token'
          $apiKeyFieldLabel.Text = 'Provider API Key'
          Set-SetupComboMode 'full'
          if (-not [string]::IsNullOrWhiteSpace($script:sessionApiKeyFallback) -and [string]::IsNullOrWhiteSpace($apiKeyBox.Text)) {
            $apiKeyBox.Text = $script:sessionApiKeyFallback
          }
          [void](Update-CodexAvailability)
          Show-Info $detail 'Đã gỡ trợ lý thành công'
          Set-NavActive 'home'
          return
        }
        Apply-ManageModeUI
        [void](Update-CodexAvailability)
        [void](Update-ModularCards)
        if ($wasManage -eq 'upgrade-openclaw') {
          $ocDoneInfo2 = if (Get-Command Get-EmTroLyOpenClawVersionInfo -ErrorAction SilentlyContinue) { Get-EmTroLyOpenClawVersionInfo -PayloadRoot $PayloadRoot } else { $null }
          if ($ocDoneInfo2 -and $ocDoneInfo2.TargetVersion -and (Get-Command Set-EmTroLyOpenClawAutoUpgradeAttempted -ErrorAction SilentlyContinue)) {
            [void](Set-EmTroLyOpenClawAutoUpgradeAttempted -TargetVersion ([string]$ocDoneInfo2.TargetVersion) -Status 'completed')
          }
          if (Get-Command Sync-OpenClawUpdateUiIndicators -ErrorAction SilentlyContinue) { Sync-OpenClawUpdateUiIndicators }
        }
        if ($wasManage -eq 'install-zalo' -or $script:openZaloQrAfterManage) {
          $script:openZaloQrAfterManage = $false
          Start-ZaloQrLoginSession
          return
        }
        Show-Info $detail 'Thực hiện thành công'
        Set-NavActive 'home'
      } else {
        $script:openZaloQrAfterManage = $false
        if (-not $script:licenseVerified -and -not $SmokeTest) {
          Show-LicenseGate $detail
          return
        }
        $safeManageDetail = Sanitize-WizardFailureSummary -Summary $detail -ExitCode $code -LastStepIndex $script:lastActiveStepIndex
        $statusText.Text = "Chưa hoàn tất: $safeManageDetail"
        if ($wasOrigin -eq 'modular') {
          $script:activeModularComponents = @()
          [void](Update-ModularCards)
          Show-ModularFailureDiagnostics -SummaryMessage $safeManageDetail -DiagPayload $diagPayload
          Set-NavActive 'modular'
        } else {
          Show-RichFailureDiagnostics -SummaryMessage $safeManageDetail -DiagPayload $diagPayload -IsManageFailure $true
          $viewDashboard.Visibility   = [System.Windows.Visibility]::Collapsed
          $viewSetupForm.Visibility   = [System.Windows.Visibility]::Collapsed
          $viewModular.Visibility     = [System.Windows.Visibility]::Collapsed
          $viewCodex.Visibility       = [System.Windows.Visibility]::Collapsed
          $viewDiagnostics.Visibility = [System.Windows.Visibility]::Collapsed
          $viewZaloQr.Visibility      = [System.Windows.Visibility]::Collapsed
          $viewProgress.Visibility    = [System.Windows.Visibility]::Visible
          Set-Buttons
        }
      }
      return
    }

    $script:resultCode = $code
    if ($code -eq 0) {
      $tokenBox.Clear()
      $apiKeyBox.Clear()
      $script:installCompleted = $true
      $script:retryEditor = $false
      Reset-ProgressVisualState
      $retryEditorPanel.Visibility = [System.Windows.Visibility]::Collapsed
      Update-ProgressFromStatus $detail
      $codexDirBox.Text = Get-CodexDefaultWorkspace
      Apply-ManageModeUI
      [void](Update-CodexAvailability)
      [void](Update-ModularCards)
      if ($wasOrigin -eq 'modular') {
        $script:activeModularComponents = @()
        if ($modProgressCard) {
          $modProgressCard.Background = New-Brush '#ECFDF5'
          $modProgressCard.BorderBrush = New-Brush '#A7F3D0'
          $modProgressCard.Visibility = [System.Windows.Visibility]::Visible
        }
        if ($modActiveCompPill) {
          $modActiveCompPill.Background = New-Brush '#D1FAE5'
          $modActiveCompPill.BorderBrush = New-Brush '#A7F3D0'
        }
        if ($modActiveCompText) {
          $modActiveCompText.Foreground = New-Brush '#065F46'
          $modActiveCompText.Text = '✓ Hoàn tất'
        }
        if ($modProgressBar) {
          $modProgressBar.Value = 100
          $modProgressBar.Foreground = New-Brush '#059669'
          $modProgressBar.Background = New-Brush '#D1FAE5'
        }
        if ($modProgressPercentText) {
          $modProgressPercentText.Foreground = New-Brush '#059669'
          $modProgressPercentText.Text = '100%'
        }
        if ($modProgressStatusText) { $modProgressStatusText.Text = $detail }
        if ($modProgressSubText) {
          $modProgressSubText.Text = if ($detail -match '/zaloqr') {
            'Đã hoàn tất! Có thể mở tab Tổng quan để quét QR Zalo hoặc dùng ngay.'
          } else {
            'Đã hoàn tất thành công ngay trên tab Cài từng phần!'
          }
        }
        if ($modFailureActions) { $modFailureActions.Visibility = [System.Windows.Visibility]::Collapsed }
        Set-NavActive 'modular'
        Show-Info "$detail`n`nBạn có thể cài tiếp các thành phần khác ngay tại tab này hoặc mở tab Công cụ Codex CLI." 'Cài đặt thành phần hoàn tất'
      } elseif ($detail -match '^Hoàn tất: Đã cài đặt') {
        Show-Info "$detail`n`nBạn có thể cài tiếp các thành phần khác hoặc mở tab Công cụ Codex CLI ngay!" 'Cài đặt thành phần hoàn tất'
        Set-NavActive 'modular'
      } elseif ($detail -match '/zaloqr') {
        Show-Info "$detail`n`nTiếp theo: Màn hình sẽ hiển thị ngay mã QR Zalo (và gửi đồng thời vào Telegram Chủ sở hữu) để bạn quét kết nối luôn!" 'Cài đặt hoàn tất'
        Start-ZaloQrLoginSession
      } else {
        Show-Info "$detail`n`nLối tắt Em Trợ Lý đã sẵn sàng trên Desktop để bạn quản lý & dùng Codex bất cứ lúc nào." 'Cài đặt hoàn tất'
        Set-NavActive 'home'
      }
    } elseif ($code -eq 3 -or (Test-Path -LiteralPath $pending -PathType Leaf)) {
      $script:resultCode = 3
      $script:retryEditor = $true
      $coreReadyText.Visibility = [System.Windows.Visibility]::Visible
      $coreReadyText.Text = '✓ OpenClaw & Telegram đã hoạt động tốt.'
      $statusText.Text = if ($code -eq 3) { $detail } else { 'Bước cài Antigravity/Codex bị gián đoạn. Nhập khóa API bên dưới rồi bấm Thử lại bước Codex.' }
      $retryEditorPanel.Visibility = [System.Windows.Visibility]::Visible
      $script:lastActiveStepIndex = 2
      $safeRetrySummary = Sanitize-WizardFailureSummary -Summary $statusText.Text -ExitCode $code -LastStepIndex 2
      if ($wasOrigin -eq 'modular') {
        $script:activeModularComponents = @()
        [void](Update-ModularCards)
        Show-ModularFailureDiagnostics -SummaryMessage $safeRetrySummary -DiagPayload $diagPayload
        Set-NavActive 'modular'
      } else {
        Show-RichFailureDiagnostics -SummaryMessage $safeRetrySummary -DiagPayload $diagPayload -IsManageFailure $false
        Set-Buttons
      }
    } else {
      $detail = Sanitize-WizardFailureSummary -Summary $detail -ExitCode $code -LastStepIndex $script:lastActiveStepIndex
      if ($null -eq $diagPayload) {
        $diagPayload = New-UnexpectedExitDiagnosticPayload -Summary $detail -ExitCode $code -LastStepIndex $script:lastActiveStepIndex
      }
      if ($wasOrigin -eq 'modular') {
        $script:activeModularComponents = @()
        [void](Update-ModularCards)
        Show-ModularFailureDiagnostics -SummaryMessage $detail -DiagPayload $diagPayload
        Set-NavActive 'modular'
      } else {
        $statusText.Text = "Cài đặt chưa hoàn tất — xem chi tiết nguyên nhân ngay bên dưới."
        Show-RichFailureDiagnostics -SummaryMessage $detail -DiagPayload $diagPayload -IsManageFailure $false
        Set-Buttons
      }
    }
  }
})

# Live Zalo QR Login Controller (Displays QR in WPF + Sends to Telegram Owner + Auto-detects Scan)
function Resolve-EmTroLyNodeBinary([string]$OpenClawRoot) {
  if ($OpenClawRoot) {
    $instFile = Join-Path $OpenClawRoot 'installer-instance.json'
    if (Test-Path -LiteralPath $instFile -PathType Leaf) {
      try {
        $inst = [IO.File]::ReadAllText($instFile, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
        if ($inst.node -and (Test-Path -LiteralPath ([string]$inst.node) -PathType Leaf)) {
          return [string]$inst.node
        }
      } catch { }
    }
  }
  $cmd = @(Get-Command node.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1)
  if ($cmd.Count -gt 0 -and $cmd[0].Source) { return $cmd[0].Source }
  if ($env:LOCALAPPDATA) {
    $depNodes = @(Get-ChildItem (Join-Path $env:LOCALAPPDATA 'MemberInstaller\dependencies\node-*\node.exe') -ErrorAction SilentlyContinue)
    if ($depNodes.Count -gt 0) { return $depNodes[0].FullName }
  }
  return ''
}

$zaloQrTimer = New-Object System.Windows.Threading.DispatcherTimer
$zaloQrTimer.Interval = [TimeSpan]::FromMilliseconds(500)
$zaloQrTimer.Add_Tick({
  if (-not $script:zaloQrRunning) { return }

  if ($script:zaloQrPngFile -and (Test-Path -LiteralPath $script:zaloQrPngFile -PathType Leaf)) {
    try {
      $itemInfo = Get-Item -LiteralPath $script:zaloQrPngFile -ErrorAction Stop
      if ($itemInfo.Length -gt 64 -and $itemInfo.LastWriteTimeUtc.Ticks -ne $script:zaloQrLoadedTicks) {
        $pngBytes = [IO.File]::ReadAllBytes($script:zaloQrPngFile)
        $pms = New-Object System.IO.MemoryStream(,$pngBytes)
        $qBmp = New-Object System.Windows.Media.Imaging.BitmapImage
        $qBmp.BeginInit()
        $qBmp.CacheOption = [System.Windows.Media.Imaging.BitmapCacheOption]::OnLoad
        $qBmp.StreamSource = $pms
        $qBmp.EndInit()
        $qBmp.Freeze()
        $pms.Dispose()
        $zaloQrImage.Source = $qBmp
        $zaloQrImage.Visibility = [System.Windows.Visibility]::Visible
        $zaloQrLoadingBox.Visibility = [System.Windows.Visibility]::Collapsed
        $zaloQrSuccessBox.Visibility = [System.Windows.Visibility]::Collapsed
        $script:zaloQrLoadedTicks = $itemInfo.LastWriteTimeUtc.Ticks
      }
    } catch { }
  }

  if ($script:zaloQrStateFile -and (Test-Path -LiteralPath $script:zaloQrStateFile -PathType Leaf)) {
    try {
      $stObj = [IO.File]::ReadAllText($script:zaloQrStateFile, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
      if ($stObj.message) { $zaloQrStatusText.Text = [string]$stObj.message }
      if ($stObj.telegramNote) {
        $zaloQrTgText.Text = [string]$stObj.telegramNote
        if ($stObj.telegramSent) {
          $zaloQrTgBanner.Background = New-Brush '#ECFDF5'
          $zaloQrTgBanner.BorderBrush = New-Brush '#A7F3D0'
          $zaloQrTgText.Foreground = New-Brush '#065F46'
        } else {
          $zaloQrTgBanner.Background = New-Brush '#F8FAFC'
          $zaloQrTgBanner.BorderBrush = New-Brush '#E2E8F0'
          $zaloQrTgText.Foreground = New-Brush '#475569'
        }
      }
      if ($stObj.phase -eq 'qr_ready' -and $stObj.expiresAt) {
        $nowMs = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
        $remainSec = [Math]::Max(0, [int][Math]::Ceiling(([double]$stObj.expiresAt - $nowMs) / 1000.0))
        $mins = [int][Math]::Floor($remainSec / 60)
        $secs = $remainSec % 60
        $zaloQrTimerText.Text = ('Còn hiệu lực: {0:D2}:{1:D2}' -f $mins, $secs)
        if ($remainSec -le 30) {
          $zaloQrTimerPill.Background = New-Brush '#FFFBEB'
          $zaloQrTimerPill.BorderBrush = New-Brush '#FDE68A'
          $zaloQrTimerText.Foreground = New-Brush '#B45309'
        } else {
          $zaloQrTimerPill.Background = New-Brush '#EFF6FF'
          $zaloQrTimerPill.BorderBrush = New-Brush '#BFDBFE'
          $zaloQrTimerText.Foreground = New-Brush '#1D4ED8'
        }
      }
      if ($stObj.connected -eq $true -or $stObj.phase -eq 'connected') {
        $tgConfirmNote = if ($stObj.telegramNote) { [string]$stObj.telegramNote } else { '✓ Đã đồng bộ kết nối Zalo thành công.' }
        Stop-ZaloQrSession
        $script:zaloConnectedState = $true
        $script:zaloInstalledState = $true
        Update-DashboardCards
        Show-ZaloConnectedView -TelegramNote $tgConfirmNote
        Show-Info 'Chúc mừng! Bạn đã quét mã QR và đăng nhập Zalo cá nhân thành công. Em Trợ Lý đã kết nối Zalo và sẵn sàng hoạt động!' 'Đăng nhập Zalo thành công'
        return
      }
    } catch { }
  }

  if ($script:zaloQrProcess -and $script:zaloQrProcess.HasExited) {
    $exitCode = $script:zaloQrProcess.ExitCode
    if ($script:zaloQrStateFile -and (Test-Path -LiteralPath $script:zaloQrStateFile -PathType Leaf)) {
      try {
        $finalObj = [IO.File]::ReadAllText($script:zaloQrStateFile, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
        if ($finalObj.connected -eq $true) { return }
        if ($finalObj.message) { $zaloQrStatusText.Text = [string]$finalObj.message }
      } catch { }
    }
    Stop-ZaloQrSession
    $zaloQrRefreshBtn.IsEnabled = $true
    $zaloQrImage.Visibility = [System.Windows.Visibility]::Collapsed
    $zaloQrLoadingBox.Visibility = [System.Windows.Visibility]::Visible
    if ($exitCode -eq 2) {
      $zaloQrTimerPill.Background = New-Brush '#FFFBEB'
      $zaloQrTimerPill.BorderBrush = New-Brush '#FDE68A'
      $zaloQrTimerText.Foreground = New-Brush '#B45309'
      $zaloQrTimerText.Text = 'Đã hết hạn'
    } else {
      $zaloQrTimerPill.Background = New-Brush '#FEF2F2'
      $zaloQrTimerPill.BorderBrush = New-Brush '#FECACA'
      $zaloQrTimerText.Foreground = New-Brush '#B91C1C'
      $zaloQrTimerText.Text = 'Chưa tạo được QR'
    }
  }
})

$liveSyncTimer = New-Object System.Windows.Threading.DispatcherTimer
$liveSyncTimer.Interval = [TimeSpan]::FromMilliseconds(650)
$liveSyncTimer.Add_Tick({
  if ($script:zaloSyncProc) {
    if ($script:zaloSyncProc.HasExited) {
      try { $script:zaloSyncProc.Dispose() } catch { }
      $script:zaloSyncProc = $null
      $liveSyncTimer.Stop()
      Update-DashboardCards
      Set-Buttons
    }
  } else {
    $liveSyncTimer.Stop()
  }
})

function Show-ZaloConnectedView([string]$TelegramNote = '') {
  Stop-ZaloQrSession
  $script:zaloConnectedState = $true
  $script:zaloInstalledState = $true
  Set-NavActive 'zaloqr'
  $headerTitle.Text = 'Trạng thái kết nối Zalo cá nhân'
  $headerSubtitle.Text = 'Tài khoản Zalo cá nhân đã kết nối trực tuyến với Em Trợ Lý'
  $zaloQrMainHeading.Text = 'Tài khoản Zalo đã kết nối'
  $zaloQrFrame.BorderBrush = New-Brush '#34D399'
  $zaloQrFrame.Background = New-Brush '#F0FDF4'
  $zaloQrImage.Visibility = [System.Windows.Visibility]::Collapsed
  $zaloQrLoadingBox.Visibility = [System.Windows.Visibility]::Collapsed
  $zaloQrSuccessBox.Visibility = [System.Windows.Visibility]::Visible
  $zaloQrTimerPill.Background = New-Brush '#ECFDF5'
  $zaloQrTimerPill.BorderBrush = New-Brush '#6EE7B7'
  $zaloQrTimerText.Foreground = New-Brush '#065F46'
  $zaloQrTimerText.Text = '✓ Đã kết nối trực tuyến'
  $zaloQrStatusText.Text = 'Em Trợ Lý đang giữ phiên kết nối Zalo cá nhân ổn định và sẵn sàng nhận/trả lời tin nhắn.'
  $zaloQrTgBanner.Background = New-Brush '#ECFDF5'
  $zaloQrTgBanner.BorderBrush = New-Brush '#A7F3D0'
  $zaloQrTgText.Foreground = New-Brush '#065F46'
  $zaloQrTgText.Text = if ($TelegramNote) { $TelegramNote } else { '✓ Không cần quét lại mã QR. Chỉ bấm "Đổi tài khoản / Tạo QR mới" nếu bạn muốn đổi sang Zalo khác.' }
  $zaloQrGuideBox.Visibility = [System.Windows.Visibility]::Collapsed
  $zaloQrRefreshBtn.Content = 'Đổi tài khoản / Tạo QR mới'
  $zaloQrRefreshBtn.IsEnabled = $true
  Update-ZaloGlobalBadges
}

function Start-ZaloQrLoginSession([switch]$ForceNewQr) {
  if (-not $script:licenseVerified -and -not $SmokeTest) {
    Show-LicenseGate 'Vui lòng kích hoạt bản quyền trước khi kết nối Zalo.'
    return
  }
  $st = Get-EmTroLyInstalledState
  if (-not $st.OpenClawInstalled) {
    Show-Error 'Hãy cài đặt Em Trợ Lý trước khi kết nối mã QR Zalo.'
    return
  }
  if (-not $st.ZaloInstalled) {
    if (-not ($st.PSObject.Properties['HasNativeConfig'] -and $st.HasNativeConfig)) {
      Show-Info "Máy đang ở chế độ 'Đã Cài Em Trợ Lý'. Hãy mở Telegram nhắn /zaloqr cho Bot đã cài sẵn để quét mã QR, hoặc bấm '← Cài đặt mới' trên màn Tổng quan nếu muốn cài đặt mới từ đầu." 'Kết nối Zalo trên máy cài sẵn'
      return
    }
    $script:openZaloQrAfterManage = $true
    Start-ManageAction 'install-zalo'
    return
  }

  if (-not $ForceNewQr) {
    $dashCheck = if (Get-Command Get-EmTroLyLiveDashboardStatus -ErrorAction SilentlyContinue) { Get-EmTroLyLiveDashboardStatus } else { $null }
    if (($dashCheck -and $dashCheck.ZaloLinked -and $dashCheck.ZaloConnected) -or $script:zaloConnectedState) {
      Show-ZaloConnectedView
      return
    }
  }

  $bridgeScript = Resolve-HelperScript 'zalo-qr-session.mjs'
  if (-not (Test-Path -LiteralPath $bridgeScript -PathType Leaf)) {
    Show-Error 'Không tìm thấy công cụ tạo mã QR Zalo (zalo-qr-session.mjs).'
    return
  }
  $nodeExe = Resolve-EmTroLyNodeBinary -OpenClawRoot $st.Root
  if (-not $nodeExe) {
    Show-Error 'Không tìm thấy Node.js để khởi tạo phiên mã QR Zalo.'
    return
  }

  Stop-ZaloQrSession
  Set-NavActive 'zaloqr'

  $zaloQrMainHeading.Text = 'Quét mã QR đăng nhập Zalo'
  $zaloQrFrame.Background = New-Brush '#FFFFFF'
  $zaloQrFrame.BorderBrush = New-Brush '#BFDBFE'
  $zaloQrImage.Source = $null
  $zaloQrImage.Visibility = [System.Windows.Visibility]::Collapsed
  $zaloQrSuccessBox.Visibility = [System.Windows.Visibility]::Collapsed
  $zaloQrLoadingBox.Visibility = [System.Windows.Visibility]::Visible
  $zaloQrTimerPill.Background = New-Brush '#EFF6FF'
  $zaloQrTimerPill.BorderBrush = New-Brush '#BFDBFE'
  $zaloQrTimerText.Foreground = New-Brush '#1D4ED8'
  $zaloQrTimerText.Text = 'Đang khởi tạo...'
  $zaloQrStatusText.Text = 'Đang tạo mã QR đăng nhập Zalo và gửi tới Telegram Chủ sở hữu...'
  $zaloQrTgBanner.Background = New-Brush '#F8FAFC'
  $zaloQrTgBanner.BorderBrush = New-Brush '#E2E8F0'
  $zaloQrTgText.Foreground = New-Brush '#475569'
  $zaloQrTgText.Text = 'Chuẩn bị gửi đồng thời mã QR qua Telegram...'
  $zaloQrGuideBox.Visibility = [System.Windows.Visibility]::Visible
  $zaloQrRefreshBtn.Content = 'Tạo mã QR mới'

  $targetOwner = $qrOwnerBox.Text.Trim()
  if ([string]::IsNullOrWhiteSpace($targetOwner) -and $st.OwnerIds) {
    $targetOwner = (($st.OwnerIds -split ',')[0]).Trim()
  }

  try {
    $script:zaloQrDir = Join-Path $env:TEMP ('emtroly-zaloqr-' + [guid]::NewGuid().ToString('N'))
    New-CodexPrivateDirectory $script:zaloQrDir
    $script:zaloQrStateFile = Join-Path $script:zaloQrDir 'state.json'
    $script:zaloQrPngFile = Join-Path $script:zaloQrDir 'qr.png'
    $script:zaloQrLoadedTicks = 0

    $argList = @(
      ('"' + $bridgeScript.Replace('"', '\"') + '"'),
      '--root', ('"' + $st.Root.Replace('"', '\"') + '"'),
      '--state-file', ('"' + $script:zaloQrStateFile.Replace('"', '\"') + '"'),
      '--qr-out', ('"' + $script:zaloQrPngFile.Replace('"', '\"') + '"'),
      '--timeout-seconds', '160'
    )
    if ($targetOwner -match '^[1-9][0-9]*$') {
      $argList += @('--owner-id', $targetOwner)
    }
    if ($ForceNewQr) {
      $argList += '--force'
    }

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $nodeExe
    $psi.Arguments = ($argList -join ' ')
    $psi.WorkingDirectory = $st.Root
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $script:zaloQrProcess = [Diagnostics.Process]::Start($psi)
    $script:zaloQrRunning = $true
    $zaloQrTimer.Start()
  } catch {
    Stop-ZaloQrSession
    Show-Error 'Không thể khởi tạo phiên đăng nhập mã QR Zalo.'
  }
}

# Codex CLI Interactive Tab Worker
function Start-CodexTask {
  if (-not $script:licenseVerified -and -not $SmokeTest) {
    Show-LicenseGate 'Vui lòng kích hoạt bản quyền trước khi sử dụng Codex CLI.'
    return
  }
  if ($script:codexRunning) { return }
  $info = Update-CodexAvailability
  if (-not $info.Available) {
    Show-Error 'Chưa tìm thấy Codex CLI trên máy. Hãy hoàn tất cài đặt hoặc bấm Sửa / Cài lại Codex.'
    return
  }
  $targetDir = $codexDirBox.Text.Trim()
  if ([string]::IsNullOrWhiteSpace($targetDir) -or -not (Test-Path -LiteralPath $targetDir -PathType Container)) {
    Show-Error 'Thư mục cần sửa không tồn tại. Hãy bấm "Chọn thư mục..." để chọn thư mục hợp lệ.'
    return
  }
  $promptText = $codexPromptBox.Text.Trim()
  if ([string]::IsNullOrWhiteSpace($promptText)) {
    Show-Error 'Hãy nhập yêu cầu tiếng Việt bạn muốn Codex thực hiện.'
    return
  }
  $fallbackKey = if (-not [string]::IsNullOrWhiteSpace($apiKeyBox.Text)) { $apiKeyBox.Text.Trim() } else { $script:sessionApiKeyFallback }
  if ([string]::IsNullOrWhiteSpace($info.CodexHome) -and [string]::IsNullOrWhiteSpace($fallbackKey)) {
    Show-Error 'Codex CLI chưa có khóa API. Hãy nhập API Key ở mục Cấu hình trước.'
    return
  }

  try {
    $script:codexPrivateDir = Join-Path $env:TEMP ('emtroly-codex-ui-' + [guid]::NewGuid().ToString('N'))
    New-CodexPrivateDirectory $script:codexPrivateDir
    $reqPath = Join-Path $script:codexPrivateDir 'request.json'
    $script:codexLogFile = Join-Path $script:codexPrivateDir 'output.txt'
    $script:codexLogOffset = 0
    [IO.File]::WriteAllText($script:codexLogFile, '', (New-Object System.Text.UTF8Encoding($false)))

    $reqData = [ordered]@{
      executable = $info.Executable
      workspace  = $targetDir
      prompt     = $promptText
      allow_edit = [bool]$codexWriteCheck.IsChecked
      codex_home = $info.CodexHome
      model      = ([string]$modelBox.SelectedItem).Trim()
      base_url   = $baseUrlBox.Text.Trim()
      api_key    = if ([string]::IsNullOrWhiteSpace($info.CodexHome)) { $fallbackKey } else { '' }
    }
    [IO.File]::WriteAllText($reqPath, ($reqData | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding($false)))

    $workerPath = Join-Path $script:codexPrivateDir 'codex-worker.ps1'
    $workerSource = [IO.File]::ReadAllText($codexHelperPath, [System.Text.Encoding]::UTF8)
    [IO.File]::WriteAllText($workerPath, $workerSource, (New-Object System.Text.UTF8Encoding($true)))

    $shellPath = Join-Path $PSHOME 'powershell.exe'
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $shellPath
    $psi.Arguments = '-NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' +
      $workerPath + '" -RunWorker -RequestFile "' + $reqPath + '" -OutputFile "' + $script:codexLogFile + '"'
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true

    $codexOutputBox.Clear()
    $script:codexProcess = [Diagnostics.Process]::Start($psi)
    $script:codexRunning = $true
    [void](Update-CodexAvailability)
    $codexStateText.Text = 'Đang thực hiện yêu cầu bằng Codex CLI...'
    $codexStateText.Foreground = New-Brush '#2563EB'
    Set-Buttons
    $codexTimer.Start()
  } catch {
    Cleanup-CodexRun
    $script:codexRunning = $false
    [void](Update-CodexAvailability)
    Set-Buttons
    Show-Error 'Không thể khởi động Codex CLI. Hãy kiểm tra quyền truy cập thư mục tạm.'
  }
}

$codexTimer = New-Object System.Windows.Threading.DispatcherTimer
$codexTimer.Interval = [TimeSpan]::FromMilliseconds(400)
$codexTimer.Add_Tick({
  if (-not $script:codexRunning) { return }
  if ($script:codexLogFile -and (Test-Path -LiteralPath $script:codexLogFile -PathType Leaf)) {
    try {
      $fullText = Read-WizardSharedUtf8File $script:codexLogFile
      if ($fullText.Length -gt $script:codexLogOffset) {
        $codexOutputBox.AppendText($fullText.Substring($script:codexLogOffset))
        $script:codexLogOffset = $fullText.Length
        $codexOutputBox.ScrollToEnd()
      }
    } catch { }
  }
  if ($script:codexProcess -and $script:codexProcess.HasExited) {
    $codexTimer.Stop()
    if ($script:codexLogFile -and (Test-Path -LiteralPath $script:codexLogFile -PathType Leaf)) {
      try {
        $fullText = Read-WizardSharedUtf8File $script:codexLogFile
        if ($fullText.Length -gt $script:codexLogOffset) {
          $codexOutputBox.AppendText($fullText.Substring($script:codexLogOffset))
          $script:codexLogOffset = $fullText.Length
          $codexOutputBox.ScrollToEnd()
        }
      } catch { }
    }
    $script:codexProcess.Dispose()
    $script:codexProcess = $null
    $script:codexRunning = $false
    Cleanup-CodexRun
    [void](Update-CodexAvailability)
    Set-Buttons
  }
})

# Event Handlers
$showSecretCheck.Add_Click({
  $mask = -not [bool]$showSecretCheck.IsChecked
  $tokenBox.UseSystemPasswordChar = $mask
  $apiKeyBox.UseSystemPasswordChar = $mask
})

$autoFetchIdBtn.Add_Click({
  $tok = $tokenBox.Text.Trim()
  if ([string]::IsNullOrWhiteSpace($tok)) {
    $ocTok = Join-Path $env:USERPROFILE 'openclaw\telegram.token'
    if (Test-Path -LiteralPath $ocTok -PathType Leaf) {
      try { $tok = ([IO.File]::ReadAllText($ocTok, [System.Text.Encoding]::UTF8)).Trim() } catch { }
    }
  }
  if ([string]::IsNullOrWhiteSpace($tok)) {
    Show-Error 'Hãy dán Telegram Bot Token vào ô phía trên trước rồi bấm Lấy ID tự động.'
    return
  }
  $autoFetchIdBtn.IsEnabled = $false
  $autoFetchIdBtn.Content = 'Đang lấy ID...'
  $liveCheckBanner.Visibility = [System.Windows.Visibility]::Visible
  $liveCheckBanner.Background = New-Brush '#EFF6FF'
  $liveCheckBanner.BorderBrush = New-Brush '#BFDBFE'
  $liveCheckText.Foreground = New-Brush '#1D4ED8'
  $liveCheckText.Text = 'Đang đọc tin nhắn gần nhất từ Telegram Bot để lấy Owner ID & Group ID...'

  Start-AsyncUiTask -Params @{ HelperPath = $wizardHelperPath; Token = $tok } -Work {
    param($HelperPath, $Token)
    . ([ScriptBlock]::Create([IO.File]::ReadAllText($HelperPath, [System.Text.Encoding]::UTF8)))
    return (Get-TelegramIdsFromBotUpdates -TelegramToken $Token)
  } -OnComplete {
    param($res, $err)
    $autoFetchIdBtn.IsEnabled = $true
    $autoFetchIdBtn.Content = 'Lấy ID tự động'
    if ($err -or -not $res) {
      $liveCheckBanner.Background = New-Brush '#FEF2F2'
      $liveCheckBanner.BorderBrush = New-Brush '#FECACA'
      $liveCheckText.Foreground = New-Brush '#B91C1C'
      $liveCheckText.Text = 'Không thể lấy ID từ Telegram. Hãy kiểm tra lại kết nối mạng.'
      return
    }
    if ($res.SuggestedOwnerId) {
      $ownersBox.Text = $res.SuggestedOwnerId
      if ([string]::IsNullOrWhiteSpace($qrOwnerBox.Text)) {
        $qrOwnerBox.Text = (($ownersBox.Text -split ',')[0]).Trim()
      }
    }
    if ($res.SuggestedGroupId) { $groupBox.Text = $res.SuggestedGroupId }
    if ($res.Ok -and ($res.SuggestedOwnerId -or $res.SuggestedGroupId)) {
      if (-not $SmokeTest) { Save-CurrentFormDraft -PreserveExistingSecrets }
      $liveCheckBanner.Background = New-Brush '#ECFDF5'
      $liveCheckBanner.BorderBrush = New-Brush '#A7F3D0'
      $liveCheckText.Foreground = New-Brush '#065F46'
      $liveCheckText.Text = '✓ ' + $res.Message
    } elseif ($res.Ok) {
      $liveCheckBanner.Background = New-Brush '#FFFBEB'
      $liveCheckBanner.BorderBrush = New-Brush '#FDE68A'
      $liveCheckText.Foreground = New-Brush '#B45309'
      $liveCheckText.Text = $res.Message
    } else {
      $liveCheckBanner.Background = New-Brush '#FEF2F2'
      $liveCheckBanner.BorderBrush = New-Brush '#FECACA'
      $liveCheckText.Foreground = New-Brush '#B91C1C'
      $liveCheckText.Text = $res.Message
    }
  }
})

if ($openTelegramWebBtn) {
  $openTelegramWebBtn.Add_Click({
    try {
      Start-Process -FilePath 'https://web.telegram.org/' | Out-Null
    } catch {
      Show-Info "Hãy mở trình duyệt truy cập https://web.telegram.org và nhắn @BotFather để lấy Telegram Bot Token." 'Mở Telegram Web'
    }
  })
}

$testConnBtn.Add_Click({
  if (-not $script:isManageMode -and -not $SmokeTest) { Save-CurrentFormDraft }
  $testConnBtn.IsEnabled = $false
  $testConnBtn.Content = 'Đang kiểm tra...'
  $liveCheckBanner.Visibility = [System.Windows.Visibility]::Visible
  $liveCheckBanner.Background = New-Brush '#EFF6FF'
  $liveCheckBanner.BorderBrush = New-Brush '#BFDBFE'
  $liveCheckText.Foreground = New-Brush '#1D4ED8'
  $liveCheckText.Text = 'Đang kiểm tra Telegram Bot Token và Provider API Key...'

  $ocRoot = Join-Path $env:USERPROFILE 'openclaw'
  Start-AsyncUiTask -Params @{
    HelperPath = $wizardHelperPath
    Token      = $tokenBox.Text.Trim()
    BaseUrl    = $baseUrlBox.Text.Trim()
    ApiKey     = $apiKeyBox.Text.Trim()
    Model      = ([string]$modelBox.SelectedItem).Trim()
    Root       = $ocRoot
  } -Work {
    param($HelperPath, $Token, $BaseUrl, $ApiKey, $Model, $Root)
    . ([ScriptBlock]::Create([IO.File]::ReadAllText($HelperPath, [System.Text.Encoding]::UTF8)))
    return (Test-EmTroLyLiveCredentials -TelegramToken $Token -BaseUrl $BaseUrl -ApiKey $ApiKey -Model $Model -OpenClawRoot $Root)
  } -OnComplete {
    param($res, $err)
    $testConnBtn.IsEnabled = $true
    $testConnBtn.Content = 'Kiểm tra kết nối'
    if ($err -or -not $res) {
      $liveCheckBanner.Background = New-Brush '#FEF2F2'
      $liveCheckBanner.BorderBrush = New-Brush '#FECACA'
      $liveCheckText.Foreground = New-Brush '#B91C1C'
      $liveCheckText.Text = 'Không thể thực hiện kiểm tra kết nối.'
      return
    }
    if ($res.AllOk) {
      $liveCheckBanner.Background = New-Brush '#ECFDF5'
      $liveCheckBanner.BorderBrush = New-Brush '#A7F3D0'
      $liveCheckText.Foreground = New-Brush '#065F46'
      $liveCheckText.Text = '✓ ' + $res.Summary
    } else {
      $liveCheckBanner.Background = New-Brush '#FFFBEB'
      $liveCheckBanner.BorderBrush = New-Brush '#FDE68A'
      $liveCheckText.Foreground = New-Brush '#B45309'
      $liveCheckText.Text = '! ' + $res.Summary
    }
  }
})

function Invoke-ExportSupportReportAction {
  try {
    $reportPath = Export-EmTroLySupportReport -PayloadRoot $PayloadRoot
    Show-Info "Đã xuất báo cáo hỗ trợ an toàn (đã ẩn toàn bộ mã bí mật) tại:`n$reportPath" 'Xuất báo cáo thành công'
    Start-Process -FilePath 'explorer.exe' -ArgumentList ('/select,"' + $reportPath + '"') | Out-Null
  } catch {
    Show-Error 'Không thể xuất file báo cáo hỗ trợ.'
  }
}

$runPreflightBtn.Add_Click({
  $runPreflightBtn.IsEnabled = $false
  $runPreflightBtn.Content = 'Đang quét...'
  $preflightListPanel.Children.Clear()
  $tbWait = New-Object System.Windows.Controls.TextBlock
  $tbWait.Text = 'Đang kiểm tra hệ điều hành, ổ cứng trống và đường truyền mạng...'
  $tbWait.Foreground = New-Brush '#2563EB'
  $tbWait.FontFamily = New-Object System.Windows.Media.FontFamily($uiFontFamily)
  [void]$preflightListPanel.Children.Add($tbWait)

  Start-AsyncUiTask -Params @{ HelperPath = $wizardHelperPath } -Work {
    param($HelperPath)
    . ([ScriptBlock]::Create([IO.File]::ReadAllText($HelperPath, [System.Text.Encoding]::UTF8)))
    return ,(Test-EmTroLyPreflightChecks)
  } -OnComplete {
    param($items, $err)
    $runPreflightBtn.IsEnabled = $true
    $runPreflightBtn.Content = 'Kiểm tra hệ thống ngay'
    $preflightListPanel.Children.Clear()
    foreach ($it in @($items)) {
      $row = New-Object System.Windows.Controls.DockPanel
      $row.Margin = New-Object System.Windows.Thickness(0, 0, 0, 8)
      $icon = New-Object System.Windows.Controls.TextBlock
      $icon.FontFamily = New-Object System.Windows.Media.FontFamily($uiFontFamily)
      $icon.FontWeight = [System.Windows.FontWeights]::Bold
      $icon.Width = 24
      $icon.Text = if ($it.Ok) { '✓' } else { '!' }
      $icon.Foreground = if ($it.Ok) { New-Brush '#059669' } else { New-Brush '#DC2626' }
      [System.Windows.Controls.DockPanel]::SetDock($icon, [System.Windows.Controls.Dock]::Left)

      $det = New-Object System.Windows.Controls.TextBlock
      $det.FontFamily = New-Object System.Windows.Media.FontFamily($uiFontFamily)
      $det.FontSize = 12.5
      $det.Text = $it.Detail
      $det.Foreground = if ($it.Ok) { New-Brush '#475569' } else { New-Brush '#B91C1C' }
      [System.Windows.Controls.DockPanel]::SetDock($det, [System.Windows.Controls.Dock]::Right)

      $lbl = New-Object System.Windows.Controls.TextBlock
      $lbl.FontFamily = New-Object System.Windows.Media.FontFamily($uiFontFamily)
      $lbl.FontSize = 13
      $lbl.FontWeight = [System.Windows.FontWeights]::SemiBold
      $lbl.Text = $it.Name
      $lbl.Foreground = New-Brush '#0F172A'

      [void]$row.Children.Add($icon)
      [void]$row.Children.Add($det)
      [void]$row.Children.Add($lbl)
      [void]$preflightListPanel.Children.Add($row)
    }
  }
})

# Navigation & Action Wiring
$navHomeBtn.Add_Click({ Set-NavActive 'home' })
$navModularBtn.Add_Click({ Set-NavActive 'modular' })
if ($navStoreBtn) { $navStoreBtn.Add_Click({ Set-NavActive 'store' }) }
if ($navSkillsBtn) { $navSkillsBtn.Add_Click({ Set-NavActive 'skills' }) }
$navConfigBtn.Add_Click({ Set-NavActive 'config' })
$navCodexBtn.Add_Click({ Set-NavActive 'codex' })
$navDiagBtn.Add_Click({ Set-NavActive 'diag' })

if ($storeAppConfigCloseBtn) {
  $storeAppConfigCloseBtn.Add_Click({
    if ($script:storeInstallProcess) { return }
    $storeAppConfigPanel.Visibility = [System.Windows.Visibility]::Collapsed
    $script:storeConfigApp = $null
  })
}
if ($storeVideoEnvKeysBtn) {
  $storeVideoEnvKeysBtn.Add_Click({
    $targetApp = $script:storeConfigApp
    if (-not $targetApp -and $script:storeCatalogCache -and $script:storeCatalogCache.Apps) {
      $targetApp = @($script:storeCatalogCache.Apps | Where-Object { [string]$_.Id -eq 'video-factory-ai' } | Select-Object -First 1)[0]
    }
    if (-not $targetApp) {
      $targetApp = [pscustomobject]@{ Id = 'video-factory-ai'; Name = 'Xưởng Video AI' }
    }
    Show-StoreAppEnvEditor $targetApp
  })
}
if ($storeAppEnvCloseBtn) {
  $storeAppEnvCloseBtn.Add_Click({
    if ($storeAppEnvPanel) { $storeAppEnvPanel.Visibility = [System.Windows.Visibility]::Collapsed }
    $script:storeEnvApp = $null
    $script:storeEnvLoadedNames = @()
    $script:storeEnvLoadedUrlNames = @()
  })
}
if ($storeAppEnvShowCheck) {
  $storeAppEnvShowCheck.Add_Click({ Update-StoreAppEnvRevealState })
}
if ($storeAppEnvOpenFolderBtn) {
  $storeAppEnvOpenFolderBtn.Add_Click({
    $envPathTxt = if ($storeAppEnvPathBox) { ([string]$storeAppEnvPathBox.Text).Trim() } else { '' }
    if ([string]::IsNullOrWhiteSpace($envPathTxt)) { return }
    $folder = Split-Path -Parent $envPathTxt
    if ($folder) {
      try {
        if (-not (Test-Path -LiteralPath $folder -PathType Container)) {
          [void][IO.Directory]::CreateDirectory($folder)
        }
        Start-Process -FilePath 'explorer.exe' -ArgumentList $folder | Out-Null
      } catch {
        Show-Error "Không thể mở thư mục: $folder"
      }
    }
  })
}
if ($storeAppEnvReloadBtn) {
  $storeAppEnvReloadBtn.Add_Click({
    if ($script:storeEnvApp) { Show-StoreAppEnvEditor $script:storeEnvApp }
  })
}
if ($storeAppEnvSaveBtn) {
  $storeAppEnvSaveBtn.Add_Click({ Invoke-SaveStoreAppEnv })
}
if ($storeAppEnvAddKeyBtn) {
  $storeAppEnvAddKeyBtn.Add_Click({
    if ($script:storeEnvVisibleKeyCount -lt 6) {
      $script:storeEnvVisibleKeyCount++
      Update-StoreAppEnvVisibleRows
    }
  })
}
if ($storeAppEnvAddUrlBtn) {
  $storeAppEnvAddUrlBtn.Add_Click({
    if ($script:storeEnvVisibleUrlCount -lt 6) {
      $script:storeEnvVisibleUrlCount++
      Update-StoreAppEnvVisibleRows
    }
  })
}
$storeAppEnvAdvancedBtn.Add_Click({
  $show = $storeAppEnvAdvancedPanel.Visibility -eq [System.Windows.Visibility]::Collapsed
  $storeAppEnvAdvancedPanel.Visibility = if ($show) { [System.Windows.Visibility]::Visible } else { [System.Windows.Visibility]::Collapsed }
  $storeAppEnvAdvancedBtn.Content = if ($show) { '▾ Thu gọn Base URL & đường dẫn .env' } else { '▸ Mở rộng Base URL & đường dẫn .env (tùy chọn)' }
})
$storeAppEnvOpenSheetBtn.Add_Click({
  $sheetUrl = [string]$storeAppEnvOpenSheetBtn.Tag
  if ($sheetUrl) {
    try { Start-Process -FilePath $sheetUrl | Out-Null } catch { Show-Error 'Không mở được Google Sheet trong trình duyệt.' }
  }
})
$window.Add_Activated({
  if ($script:storeEnvApp -and $storeAppEnvPanel.IsVisible) {
    if ($script:storeEnvApp.Id -eq 'social-auto-publisher') {
      Update-StoreAppEnvSocialConnectionState (Get-EmTroLyAppEnvState -AppOrId $script:storeEnvApp)
    } elseif ($script:storeEnvApp.Id -eq 'fanpage-auto-reply') {
      Update-StoreAppEnvFanpageConnectionState (Get-EmTroLyAppEnvState -AppOrId $script:storeEnvApp)
    }
  }
})
if ($storeAppEnvOpenDashboardBtn) {
  $storeAppEnvOpenDashboardBtn.Add_Click({
    $targetApp = $script:storeEnvApp
    if (-not $targetApp -or [string]$targetApp.Id -ne 'fanpage-auto-reply') { return }
    $savedState = Invoke-SaveStoreAppEnv -PassThru
    if (-not $savedState) { return }
    $appRoot = Split-Path -Parent ([string]$savedState.EnvPath)
    $dashLauncher = Join-Path $appRoot 'launch-dashboard.ps1'
    if (-not (Test-Path -LiteralPath $dashLauncher -PathType Leaf)) {
      $repoDashLauncher = Join-Path $PayloadRoot 'modules\facebook-fanpage-auto-reply\launch-dashboard.ps1'
      if (Test-Path -LiteralPath $repoDashLauncher -PathType Leaf) { $dashLauncher = $repoDashLauncher }
    }
    if (-not (Test-Path -LiteralPath $dashLauncher -PathType Leaf)) {
      Show-Error 'Chưa tìm thấy launch-dashboard.ps1. Hãy cài đặt hoặc cập nhật Chăm Sóc Fanpage AI trước.'
      return
    }
    $portRaw = ([string]$savedState.AllValues['DASHBOARD_PORT']).Trim()
    $portNum = 8825
    if ($portRaw -match '^\d+$') { $portNum = [int]$portRaw }
    try {
      $psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
      $psi = New-Object System.Diagnostics.ProcessStartInfo
      $psi.FileName = $psExe
      $psi.Arguments = '-NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $dashLauncher + '" -AppRoot "' + $appRoot + '" -Port ' + $portNum
      $psi.UseShellExecute = $false
      $psi.CreateNoWindow = $true
      [void][System.Diagnostics.Process]::Start($psi)
    } catch {
      Show-Error "Không mở được Bảng điều khiển Fanpage AI: $($_.Exception.Message)"
    }
  })
}
if ($storeAppEnvChannelWizardBtn) {
  $storeAppEnvChannelWizardBtn.Add_Click({
    $targetApp = $script:storeEnvApp
    if (-not $targetApp) { return }
    $appId = [string]$targetApp.Id
    if ($appId -notin @('social-auto-publisher', 'fanpage-auto-reply')) { return }
    $savedState = Invoke-SaveStoreAppEnv -PassThru
    if (-not $savedState) { return }
    $appRoot = Split-Path -Parent ([string]$savedState.EnvPath)
    if ($appId -eq 'fanpage-auto-reply') {
      $launcher = Join-Path $appRoot 'launch-fanpage-connector.ps1'
      if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
        $repoLauncher = Join-Path $PayloadRoot 'modules\facebook-fanpage-auto-reply\launch-fanpage-connector.ps1'
        if (Test-Path -LiteralPath $repoLauncher -PathType Leaf) { $launcher = $repoLauncher }
      }
      if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
        Show-Error 'Chưa tìm thấy wizard kết nối Fanpage. Hãy cài đặt hoặc cập nhật Chăm Sóc Fanpage AI rồi thử lại.'
        return
      }
    } else {
      $launcher = Join-Path $appRoot 'launch-channel-connector.ps1'
      if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
        $repoLauncher = Join-Path $PayloadRoot 'modules\social-auto-publisher\launch-channel-connector.ps1'
        if (Test-Path -LiteralPath $repoLauncher -PathType Leaf) { $launcher = $repoLauncher }
      }
      if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
        Show-Error "Chưa tìm thấy wizard kết nối kênh. Hãy cập nhật Đăng Bài Tự Động rồi thử lại."
        return
      }
    }
    try {
      $psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
      $psi = New-Object System.Diagnostics.ProcessStartInfo
      $psi.FileName = $psExe
      $psi.Arguments = '-NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $launcher + '" -AppRoot "' + $appRoot + '"'
      $psi.UseShellExecute = $false
      $psi.CreateNoWindow = $true
      [void][System.Diagnostics.Process]::Start($psi)
    } catch {
      Show-Error "Không mở được wizard kết nối kênh: $($_.Exception.Message)"
    }
  })
}
for ($slotIdx = 0; $slotIdx -lt $storeAppEnvClearBtns.Count; $slotIdx++) {
  $clrBtn = $storeAppEnvClearBtns[$slotIdx]
  if (-not $clrBtn) { continue }
  $clrBtn.Tag = $slotIdx
  $clrBtn.Add_Click({
    param($sender, $e)
    $idx = [int]$sender.Tag
    if ($idx -ge 0 -and $idx -lt $storeAppEnvKeyVals.Count -and $storeAppEnvKeyVals[$idx]) {
      $storeAppEnvKeyVals[$idx].Clear()
    }
    if ($storeAppEnvStatusText) {
      $storeAppEnvStatusText.Foreground = New-Brush '#B45309'
      $storeAppEnvStatusText.Text = "Đã xóa API Key ở dòng số $($idx + 1). Bấm 'Lưu & Cập nhật (.env)' để ghi vào tệp .env."
    }
  })
}
for ($uIdx = 0; $uIdx -lt $storeAppEnvUrlClearBtns.Count; $uIdx++) {
  $uClrBtn = $storeAppEnvUrlClearBtns[$uIdx]
  if (-not $uClrBtn) { continue }
  $uClrBtn.Tag = $uIdx
  $uClrBtn.Add_Click({
    param($sender, $e)
    $idx = [int]$sender.Tag
    if ($idx -ge 0 -and $idx -lt $storeAppEnvUrlVals.Count -and $storeAppEnvUrlVals[$idx]) {
      $storeAppEnvUrlVals[$idx].Text = ''
    }
    if ($storeAppEnvStatusText) {
      $storeAppEnvStatusText.Foreground = New-Brush '#B45309'
      $storeAppEnvStatusText.Text = "Đã xóa Base URL ở dòng số $($idx + 1). Bấm 'Lưu & Cập nhật (.env)' để ghi vào tệp .env."
    }
  })
}
if ($storeVideoModeBox) { $storeVideoModeBox.Add_SelectionChanged({ Update-StoreVideoModeState }) }
if ($storeAppConfigInstallBtn) { $storeAppConfigInstallBtn.Add_Click({ Start-StoreVideoInstall }) }
if ($storeVideoOpenStudioBtn) { $storeVideoOpenStudioBtn.Add_Click({ Open-StoreVideoStudio }) }
if ($storeVideoViewLogBtn) { $storeVideoViewLogBtn.Add_Click({ Toggle-StoreVideoLogPanel }) }
if ($storeVideoViewLogTopBtn) { $storeVideoViewLogTopBtn.Add_Click({ Toggle-StoreVideoLogPanel }) }
if ($storeVideoHideLogBtn) { $storeVideoHideLogBtn.Add_Click({ Hide-StoreVideoLogPanel }) }
if ($storeVideoCopyLogBtn) { $storeVideoCopyLogBtn.Add_Click({ Invoke-CopyStoreVideoLog }) }
if ($storeVideoOpenLogFileBtn) { $storeVideoOpenLogFileBtn.Add_Click({ Invoke-OpenStoreVideoLogFile }) }

$script:lastComboClickTick = 0L
function Invoke-SetupComboCardSelection([string]$CardMode) {
  $nowTicks = [DateTime]::UtcNow.Ticks
  if (($nowTicks - $script:lastComboClickTick) -lt 1800000L) { return }
  $script:lastComboClickTick = $nowTicks
  if ($CardMode -eq 'installed') {
    Enter-InstalledEmTroLyMode
  } else {
    Set-SetupComboMode $CardMode
  }
}
if ($comboFullOption) {
  $comboFullOption.Tag = 'full'
  $comboFullOption.Add_PreviewMouseLeftButtonDown({ param($s, $e) $e.Handled = $true; Invoke-SetupComboCardSelection ([string]$s.Tag) })
  $comboFullOption.Add_MouseLeftButtonUp({ param($s, $e) Invoke-SetupComboCardSelection ([string]$s.Tag) })
}
if ($comboDevOption) {
  $comboDevOption.Tag = 'dev3'
  $comboDevOption.Add_PreviewMouseLeftButtonDown({ param($s, $e) $e.Handled = $true; Invoke-SetupComboCardSelection ([string]$s.Tag) })
  $comboDevOption.Add_MouseLeftButtonUp({ param($s, $e) Invoke-SetupComboCardSelection ([string]$s.Tag) })
}
if ($comboInstalledOption) {
  $comboInstalledOption.Tag = 'installed'
  $comboInstalledOption.Add_PreviewMouseLeftButtonDown({ param($s, $e) $e.Handled = $true; Invoke-SetupComboCardSelection ([string]$s.Tag) })
  $comboInstalledOption.Add_MouseLeftButtonUp({ param($s, $e) Invoke-SetupComboCardSelection ([string]$s.Tag) })
  $comboInstalledOption.Add_MouseEnter({
    if (-not $script:isManageMode) {
      $comboInstalledOption.Background = New-Brush '#DCFCE7'
      $comboInstalledOption.BorderBrush = New-Brush '#059669'
    }
  })
  $comboInstalledOption.Add_MouseLeave({
    if (-not $script:isManageMode) {
      $comboInstalledOption.Background = New-Brush '#F0FDF4'
      $comboInstalledOption.BorderBrush = New-Brush '#34D399'
    }
  })
}
if ($headerAlreadyInstalledBtn) { $headerAlreadyInstalledBtn.Add_Click({ Enter-InstalledEmTroLyMode }) }
if ($storeSearchBox) {
  $storeSearchBox.Add_TextChanged({
    if ($storeSearchPlaceholder) {
      $storeSearchPlaceholder.Visibility = if ($storeSearchBox.Text.Length -gt 0) { [System.Windows.Visibility]::Collapsed } else { [System.Windows.Visibility]::Visible }
    }
    Update-StoreView -SkipReload
  })
}
if ($storeSyncGitHubBtn) { $storeSyncGitHubBtn.Add_Click({ Sync-EmTroLySkillsFromGitHubUi }) }
if ($storeRefreshBtn) { $storeRefreshBtn.Add_Click({ Update-StoreView }) }
if ($storeComboBtn) {
  $storeComboBtn.Add_Click({
    if (-not $script:activeStoreCombo) { return }
    if ([string]$script:activeStoreCombo.ActionType -eq 'skill-pack') {
      $cbPackId = if ($script:activeStoreCombo.SkillPackId) { [string]$script:activeStoreCombo.SkillPackId } else { 'skill-pack-all-customer' }
      Apply-EmTroLySkillPackUi -PackId $cbPackId -DisplayName ([string]$script:activeStoreCombo.Name)
      return
    }
    if ($script:activeStoreCombo.Components) {
      Start-ModularInstall @($script:activeStoreCombo.Components)
    }
  })
}

if ($headerQuickBtn) {
  $headerQuickBtn.Add_Click({
    if ($script:installRunning -or $script:retryEditor) { return }
    if ($script:currentView -eq 'codex') { Set-NavActive 'home' } else { Set-NavActive 'codex' }
  })
}

# GitHub Self-Update Check, Notification Banner & SHA-256 Verified Auto-Update
$appUpdatePollTimer = New-Object System.Windows.Threading.DispatcherTimer
$appUpdatePollTimer.Interval = [TimeSpan]::FromMilliseconds(150)
$appUpdatePollTimer.Add_Tick({
  if (-not $script:appUpdateDownloading -or [string]::IsNullOrWhiteSpace($script:appUpdateStatusFile)) { return }
  if (Test-Path -LiteralPath $script:appUpdateStatusFile -PathType Leaf) {
    try {
      $msgTxt = ([IO.File]::ReadAllText($script:appUpdateStatusFile, [System.Text.Encoding]::UTF8)).Trim()
      if ($msgTxt) {
        if ($appUpdateTitleText) { $appUpdateTitleText.Text = $msgTxt }
        if ($diagUpdateStatusText) { $diagUpdateStatusText.Text = $msgTxt }
        if ($appUpdateProgressBar -and $msgTxt -match '(?<!\d)(\d{1,3})%') {
          $pctVal = [Math]::Max(4, [Math]::Min(100, [int]$Matches[1]))
          $appUpdateProgressBar.IsIndeterminate = $false
          $appUpdateProgressBar.Value = $pctVal
        }
      }
    } catch { }
  }
})

function Start-AppSelfUpdate {
  if ($script:installRunning -or $script:codexRunning) {
    Show-Error 'Hãy đợi tiến trình đang chạy hoàn tất trước khi cập nhật phiên bản ứng dụng.'
    return
  }
  if ($script:appUpdateDownloading -or -not $script:latestUpdateInfo -or -not $script:latestUpdateInfo.HasUpdate) {
    return
  }
  $upd = $script:latestUpdateInfo
  $script:appUpdateDownloading = $true
  $script:appUpdateStatusFile = Join-Path ([IO.Path]::GetTempPath()) ('emtroly-app-update-' + [guid]::NewGuid().ToString('N') + '.status')

  if ($appUpdateBanner) { $appUpdateBanner.Visibility = [System.Windows.Visibility]::Visible }
  if ($appUpdateBadgeText) { $appUpdateBadgeText.Text = "v$($upd.LatestVersion)" }
  if ($appUpdateTitleText) { $appUpdateTitleText.Text = "Đang kết nối GitHub tải bản cập nhật Em Trợ Lý v$($upd.LatestVersion)..." }
  if ($appUpdateProgressBar) {
    $appUpdateProgressBar.Visibility = [System.Windows.Visibility]::Visible
    $appUpdateProgressBar.IsIndeterminate = $false
    $appUpdateProgressBar.Value = 5
  }
  if ($appUpdateNowBtn) {
    $appUpdateNowBtn.IsEnabled = $false
    $appUpdateNowBtn.Content = 'Đang cập nhật...'
  }
  if ($appUpdateDismissBtn) { $appUpdateDismissBtn.IsEnabled = $false }
  if ($headerUpdateBtn) {
    $headerUpdateBtn.IsEnabled = $false
    $headerUpdateBtn.Content = 'Đang cập nhật...'
  }
  if ($diagCheckUpdateBtn) {
    $diagCheckUpdateBtn.IsEnabled = $false
    $diagCheckUpdateBtn.Content = 'Đang tải bản cập nhật...'
  }
  $appUpdatePollTimer.Start()

  Start-AsyncUiTask -Params @{
    HelperPath = $wizardHelperPath
    UpdateObj  = $upd
    StatusPath = $script:appUpdateStatusFile
  } -Work {
    param($HelperPath, $UpdateObj, $StatusPath)
    . ([ScriptBlock]::Create([IO.File]::ReadAllText($HelperPath, [System.Text.Encoding]::UTF8)))
    return (Install-EmTroLyAppUpdate -UpdateInfo $UpdateObj -StatusFile $StatusPath)
  } -OnComplete {
    param($res, $err)
    $appUpdatePollTimer.Stop()
    if ($script:appUpdateStatusFile -and (Test-Path -LiteralPath $script:appUpdateStatusFile -PathType Leaf)) {
      Remove-Item -LiteralPath $script:appUpdateStatusFile -Force -ErrorAction SilentlyContinue
    }
    $script:appUpdateStatusFile = ''
    $script:appUpdateDownloading = $false

    if ($err -or -not $res -or -not $res.Ok) {
      $errDetail = if ($err -and $err.Exception) { [string]$err.Exception.Message } else { 'Không thể tải hoặc xác minh gói cập nhật từ GitHub.' }
      $retryVer = if ($script:latestUpdateInfo -and $script:latestUpdateInfo.LatestVersion) { [string]$script:latestUpdateInfo.LatestVersion } else { '' }
      if ($appUpdateProgressBar) { $appUpdateProgressBar.Visibility = [System.Windows.Visibility]::Collapsed }
      if ($appUpdateNowBtn) {
        $appUpdateNowBtn.IsEnabled = $true
        $appUpdateNowBtn.Content = "↑ Thử cập nhật lại"
      }
      if ($appUpdateDismissBtn) { $appUpdateDismissBtn.IsEnabled = $true }
      if ($headerUpdateBtn) {
        $headerUpdateBtn.IsEnabled = (-not $script:installRunning)
        $headerUpdateBtn.Content = if ($retryVer) { "↑ Cập nhật v$retryVer" } else { '↻ Kiểm tra cập nhật' }
      }
      if ($diagCheckUpdateBtn) {
        $diagCheckUpdateBtn.IsEnabled = (-not $script:installRunning)
        $diagCheckUpdateBtn.Content = if ($retryVer) { "↑ Cập nhật lên v$retryVer" } else { '↻ Kiểm tra & Cập nhật phiên bản' }
      }
      if ($appUpdateTitleText) { $appUpdateTitleText.Text = "Cập nhật chưa hoàn tất: $errDetail" }
      if ($diagUpdateStatusText) { $diagUpdateStatusText.Text = "Cập nhật chưa hoàn tất: $errDetail" }
      Show-Error "Không thể hoàn tất cập nhật phiên bản mới:`n$errDetail"
      return
    }

    if ($appUpdateProgressBar) { $appUpdateProgressBar.Value = 100 }
    if ($appUpdateTitleText) { $appUpdateTitleText.Text = "✓ Đã tải & xác minh an toàn SHA-256 bản v$($res.Version)! Đang mở phiên bản mới..." }
    if ($diagUpdateStatusText) { $diagUpdateStatusText.Text = "✓ Đã tải sẵn sàng bản v$($res.Version): $($res.ExePath)" }

    if (-not $SmokeTest -and -not $script:isManageMode -and $script:draftDirty) {
      Save-CurrentFormDraft
    }
    $script:relaunchingForUpdate = $true
    $script:resultCode = 0

    if ($env:EMTROLY_TEST_SKIP_UPDATE_RELAUNCH -eq '1') {
      if ($appUpdateNowBtn) { $appUpdateNowBtn.Content = "✓ Đã cập nhật v$($res.Version)" }
      if ($headerUpdateBtn) { $headerUpdateBtn.Content = "✓ Đã tải v$($res.Version)" }
      return
    }

    try {
      if ($script:singleInstanceMutex) {
        try { $script:singleInstanceMutex.ReleaseMutex() } catch { }
        try { $script:singleInstanceMutex.Dispose() } catch { }
        $script:singleInstanceMutex = $null
      }
      if (Get-Command Set-EmTroLyPendingOpenClawAutoUpgrade -ErrorAction SilentlyContinue) {
        [void](Set-EmTroLyPendingOpenClawAutoUpgrade -FromVersion ([string]$appVersionObj.InstallerVersion) -ToVersion ([string]$res.Version))
      }
      Start-EmTroLyUpdatedInstallerHandoff -InstallerExePath ([string]$res.ExePath) -WaitParentPid $PID
      $window.Close()
    } catch {
      $script:relaunchingForUpdate = $false
      Show-Info "Đã tải bản cập nhật v$($res.Version) tại:`n$($res.ExePath)`n`nHãy mở tệp này để hoàn tất cập nhật." 'Đã tải xong bản mới'
    }
  }
}

function Sync-OpenClawUpdateUiIndicators {
  if ($script:latestUpdateInfo -and $script:latestUpdateInfo.HasUpdate) { return }
  $ocNow = if (Get-Command Get-EmTroLyOpenClawVersionInfo -ErrorAction SilentlyContinue) {
    Get-EmTroLyOpenClawVersionInfo -PayloadRoot $PayloadRoot
  } else { $null }
  if ($ocNow -and $ocNow.Installed -and $ocNow.NeedsUpgrade) {
    if ($headerUpdateBtn -and -not $script:appUpdateChecking -and -not $script:appUpdateDownloading) {
      $headerUpdateBtn.Content = "↑ Cập nhật OpenClaw v$($ocNow.TargetVersion)"
      $headerUpdateBtn.Style = $window.FindResource('PrimaryBtn')
    }
    if ($sidebarUpdateLinkBtn) {
      $sidebarUpdateLinkBtn.Content = "↑ OpenClaw v$($ocNow.TargetVersion)"
    }
    if ($diagCheckUpdateBtn) {
      $diagCheckUpdateBtn.Content = "↑ Cập nhật OpenClaw lên v$($ocNow.TargetVersion)"
    }
    if ($diagUpdateStatusText) {
      $diagUpdateStatusText.Text = "Ứng dụng Em Trợ Lý đã là bản mới nhất, nhưng OpenClaw trên máy đang chạy v$($ocNow.InstalledVersion) — bấm để tự động nâng cấp lên v$($ocNow.TargetVersion) ngay."
    }
    if ($appUpdateBanner -and -not $script:appUpdateDownloading) {
      $appUpdateBadgeText.Text = "OpenClaw v$($ocNow.TargetVersion)"
      $appUpdateTitleText.Text = "Đã có OpenClaw mới v$($ocNow.TargetVersion) (máy đang chạy v$($ocNow.InstalledVersion)) — bấm để cập nhật tự động, giữ nguyên 100% cấu hình."
      $appUpdateNowBtn.Content = "↑ Cập nhật OpenClaw"
      $appUpdateNowBtn.IsEnabled = (-not $script:installRunning)
      $appUpdateDismissBtn.IsEnabled = $true
      $appUpdateProgressBar.Visibility = [System.Windows.Visibility]::Collapsed
      $appUpdateBanner.Visibility = [System.Windows.Visibility]::Visible
    }
  } else {
    if ($headerUpdateBtn -and -not $script:appUpdateChecking -and -not $script:appUpdateDownloading) {
      $headerUpdateBtn.Content = '↻ Kiểm tra cập nhật'
      $headerUpdateBtn.Style = $window.FindResource('SecondaryBtn')
    }
    if ($sidebarUpdateLinkBtn) { $sidebarUpdateLinkBtn.Content = 'Cập nhật' }
    if ($diagCheckUpdateBtn) { $diagCheckUpdateBtn.Content = '↻ Kiểm tra & Cập nhật phiên bản' }
    if ($appUpdateBanner -and -not $script:appUpdateDownloading -and -not ($script:latestUpdateInfo -and $script:latestUpdateInfo.HasUpdate)) {
      $appUpdateBanner.Visibility = [System.Windows.Visibility]::Collapsed
    }
  }
}

function Invoke-StartupAutoOpenClawUpgradeIfNeeded {
  if ($script:autoOpenClawUpgradeChecked) { return }
  if ($SmokeTest -or -not [string]::IsNullOrEmpty($env:TEST_MODE) -or $env:EMTROLY_DISABLE_AUTO_OPENCLAW_UPGRADE -eq '1') { return }
  if (-not $script:licenseVerified -or $script:installRunning -or $script:codexRunning) { return }
  $script:autoOpenClawUpgradeChecked = $true

  $ocCheck = if (Get-Command Get-EmTroLyOpenClawVersionInfo -ErrorAction SilentlyContinue) {
    Get-EmTroLyOpenClawVersionInfo -PayloadRoot $PayloadRoot
  } else { $null }
  $pendingMarker = if (Get-Command Consume-EmTroLyPendingOpenClawAutoUpgrade -ErrorAction SilentlyContinue) {
    Consume-EmTroLyPendingOpenClawAutoUpgrade
  } else { $null }
  if (-not $ocCheck -or -not $ocCheck.Installed -or -not $ocCheck.EmTroLyInstanceInstalled -or -not $ocCheck.NeedsUpgrade) { return }

  $targetVerNow = [string]$ocCheck.TargetVersion
  $alreadyTried = if (Get-Command Test-EmTroLyOpenClawAutoUpgradeAttempted -ErrorAction SilentlyContinue) {
    Test-EmTroLyOpenClawAutoUpgradeAttempted -TargetVersion $targetVerNow
  } else { $false }
  if (-not $pendingMarker -and -not $script:appUiSyncedOnStartup -and $alreadyTried) { return }

  if (Get-Command Set-EmTroLyOpenClawAutoUpgradeAttempted -ErrorAction SilentlyContinue) {
    [void](Set-EmTroLyOpenClawAutoUpgradeAttempted -TargetVersion $targetVerNow -Status 'started')
  }
  Start-ManageAction 'upgrade-openclaw'
}

function Start-AppUpdateCheck([switch]$Interactive) {
  if ($script:appUpdateChecking -or $script:appUpdateDownloading) { return }
  $script:appUpdateChecking = $true
  $script:appUpdateInteractive = [bool]$Interactive
  if ($headerUpdateBtn) {
    $headerUpdateBtn.IsEnabled = $false
    $headerUpdateBtn.Content = 'Đang kiểm tra...'
  }
  if ($diagCheckUpdateBtn) {
    $diagCheckUpdateBtn.IsEnabled = $false
    $diagCheckUpdateBtn.Content = 'Đang kiểm tra GitHub...'
  }
  if ($script:appUpdateInteractive -and $diagUpdateStatusText) {
    $diagUpdateStatusText.Text = 'Đang kiểm tra phiên bản mới nhất trên GitHub...'
  }

  Start-AsyncUiTask -Params @{
    HelperPath = $wizardHelperPath
    PayloadDir = $PayloadRoot
    CurVer     = [string]$appVersionObj.InstallerVersion
  } -Work {
    param($HelperPath, $PayloadDir, $CurVer)
    . ([ScriptBlock]::Create([IO.File]::ReadAllText($HelperPath, [System.Text.Encoding]::UTF8)))
    return (Get-EmTroLyAppUpdateInfo -PayloadRoot $PayloadDir -CurrentVersion $CurVer)
  } -OnComplete {
    param($res, $err)
    $wasInteractive = [bool]$script:appUpdateInteractive
    $script:appUpdateChecking = $false
    $script:appUpdateInteractive = $false
    $canEnable = (-not $script:installRunning -and -not $script:appUpdateDownloading)
    if ($headerUpdateBtn) { $headerUpdateBtn.IsEnabled = $canEnable }
    if ($diagCheckUpdateBtn) { $diagCheckUpdateBtn.IsEnabled = $canEnable }

    if ($err -or -not $res -or -not $res.Ok) {
      if ($headerUpdateBtn) {
        $headerUpdateBtn.Content = '↻ Kiểm tra cập nhật'
        $headerUpdateBtn.Style = $window.FindResource('SecondaryBtn')
      }
      if ($diagCheckUpdateBtn) { $diagCheckUpdateBtn.Content = '↻ Kiểm tra & Cập nhật phiên bản' }
      $failMsg = if ($res -and $res.Message) { [string]$res.Message } else { 'Không kiểm tra được phiên bản mới trên GitHub. Hãy kiểm tra kết nối mạng.' }
      if ($diagUpdateStatusText) { $diagUpdateStatusText.Text = $failMsg }
      if ($wasInteractive) { Show-Error $failMsg }
      return
    }

    if ($res.HasUpdate) {
      $script:latestUpdateInfo = $res
      if ($headerUpdateBtn) {
        $headerUpdateBtn.Content = "↑ Cập nhật v$($res.LatestVersion)"
        $headerUpdateBtn.Style = $window.FindResource('PrimaryBtn')
      }
      if ($sidebarUpdateLinkBtn) {
        $sidebarUpdateLinkBtn.Content = "↑ Có bản v$($res.LatestVersion)"
      }
      if ($diagCheckUpdateBtn) {
        $diagCheckUpdateBtn.Content = "↑ Cập nhật lên v$($res.LatestVersion)"
      }
      if ($diagUpdateStatusText) {
        $diagUpdateStatusText.Text = "Đã có phiên bản mới v$($res.LatestVersion) trên GitHub (phiên bản đang chạy: v$($res.CurrentVersion)). Bấm nút bên phải để tải và cập nhật ngay."
      }
      if ($appUpdateBanner) {
        $appUpdateBadgeText.Text = "v$($res.LatestVersion)"
        $appUpdateTitleText.Text = "Đã có phiên bản mới Em Trợ Lý v$($res.LatestVersion) trên GitHub (đang dùng v$($res.CurrentVersion)) — giữ nguyên dữ liệu & bản quyền."
        $appUpdateNowBtn.Content = "↑ Cập nhật ngay"
        $appUpdateNowBtn.IsEnabled = $true
        $appUpdateDismissBtn.IsEnabled = $true
        $appUpdateProgressBar.Visibility = [System.Windows.Visibility]::Collapsed
        $appUpdateBanner.Visibility = [System.Windows.Visibility]::Visible
      }
      if ($wasInteractive) {
        $notesPart = if ($res.ReleaseNotes) { "`n`nĐiểm mới:`n$($res.ReleaseNotes)" } else { '' }
        $askUpd = [System.Windows.MessageBox]::Show(
          $window,
          "Đã có phiên bản mới Em Trợ Lý v$($res.LatestVersion) trên GitHub (phiên bản hiện tại: v$($res.CurrentVersion)).$notesPart`n`nBạn có muốn tự động tải về và cập nhật ngay bây giờ không?`n(Giữ nguyên 100% cấu hình trợ lý, dữ liệu và khóa bản quyền trên máy)",
          'Có phiên bản mới trên GitHub',
          [System.Windows.MessageBoxButton]::YesNo,
          [System.Windows.MessageBoxImage]::Information
        )
        if ($askUpd -eq [System.Windows.MessageBoxResult]::Yes) {
          Start-AppSelfUpdate
        }
      }
      return
    }

    $script:latestUpdateInfo = $res
    if ($diagUpdateStatusText) { $diagUpdateStatusText.Text = [string]$res.Message }
    Sync-OpenClawUpdateUiIndicators
    $ocAfterCheck = if (Get-Command Get-EmTroLyOpenClawVersionInfo -ErrorAction SilentlyContinue) {
      Get-EmTroLyOpenClawVersionInfo -PayloadRoot $PayloadRoot
    } else { $null }
    if ($wasInteractive) {
      if ($ocAfterCheck -and $ocAfterCheck.Installed -and $ocAfterCheck.NeedsUpgrade -and -not $script:installRunning) {
        $askOcUpg = [System.Windows.MessageBox]::Show(
          $window,
          "Ứng dụng Em Trợ Lý đã ở phiên bản mới nhất (v$($res.CurrentVersion)), nhưng OpenClaw trên máy đang chạy v$($ocAfterCheck.InstalledVersion).`n`nBạn có muốn tự động cập nhật OpenClaw lên v$($ocAfterCheck.TargetVersion) ngay bây giờ không? (Giữ nguyên 100% cấu hình, Telegram & Zalo)",
          "Cập nhật OpenClaw v$($ocAfterCheck.TargetVersion)",
          [System.Windows.MessageBoxButton]::YesNo,
          [System.Windows.MessageBoxImage]::Question
        )
        if ($askOcUpg -eq [System.Windows.MessageBoxResult]::Yes) {
          Start-ManageAction 'upgrade-openclaw'
        }
      } else {
        $titleTxt = if ($res.BuildingAssets) { 'Phiên bản mới đang đóng gói' } else { 'Đã là phiên bản mới nhất' }
        Show-Info ([string]$res.Message) $titleTxt
      }
    }
  }
}

$invokeHeaderOrDiagUpdateClick = {
  if ($script:installRunning -or $script:appUpdateChecking -or $script:appUpdateDownloading) { return }
  $ocNowClick = if (Get-Command Get-EmTroLyOpenClawVersionInfo -ErrorAction SilentlyContinue) {
    Get-EmTroLyOpenClawVersionInfo -PayloadRoot $PayloadRoot
  } else { $null }
  if ($script:latestUpdateInfo -and $script:latestUpdateInfo.HasUpdate) {
    $updNow = $script:latestUpdateInfo
    $notesSnippet = if ($updNow.ReleaseNotes) { "`n`nĐiểm mới:`n$($updNow.ReleaseNotes)" } else { '' }
    $confirmUp = [System.Windows.MessageBox]::Show(
      $window,
      "Cập nhật Em Trợ Lý từ v$($updNow.CurrentVersion) lên phiên bản mới v$($updNow.LatestVersion) ngay bây giờ?$notesSnippet`n`nỨng dụng sẽ tự động tải gói chính thức từ GitHub, xác thực SHA-256 và khởi động lại vào phiên bản mới (giữ nguyên toàn bộ dữ liệu & bản quyền).",
      "Cập nhật Em Trợ Lý v$($updNow.LatestVersion)",
      [System.Windows.MessageBoxButton]::YesNo,
      [System.Windows.MessageBoxImage]::Question
    )
    if ($confirmUp -eq [System.Windows.MessageBoxResult]::Yes) {
      Start-AppSelfUpdate
    }
  } elseif ($ocNowClick -and $ocNowClick.Installed -and $ocNowClick.NeedsUpgrade) {
    Start-ManageAction 'upgrade-openclaw'
  } else {
    Start-AppUpdateCheck -Interactive
  }
}

if ($headerUpdateBtn) { $headerUpdateBtn.Add_Click($invokeHeaderOrDiagUpdateClick) }
if ($sidebarUpdateLinkBtn) { $sidebarUpdateLinkBtn.Add_Click($invokeHeaderOrDiagUpdateClick) }
if ($diagCheckUpdateBtn) { $diagCheckUpdateBtn.Add_Click($invokeHeaderOrDiagUpdateClick) }
if ($appUpdateNowBtn) {
  $appUpdateNowBtn.Add_Click({
    if ($script:installRunning -or $script:appUpdateDownloading) { return }
    if ($script:latestUpdateInfo -and $script:latestUpdateInfo.HasUpdate) {
      Start-AppSelfUpdate
      return
    }
    $ocNowBtn = if (Get-Command Get-EmTroLyOpenClawVersionInfo -ErrorAction SilentlyContinue) {
      Get-EmTroLyOpenClawVersionInfo -PayloadRoot $PayloadRoot
    } else { $null }
    if ($ocNowBtn -and $ocNowBtn.Installed -and $ocNowBtn.NeedsUpgrade) {
      Start-ManageAction 'upgrade-openclaw'
    } else {
      Start-AppSelfUpdate
    }
  })
}
if ($appUpdateDismissBtn) {
  $appUpdateDismissBtn.Add_Click({
    if (-not $script:appUpdateDownloading -and $appUpdateBanner) {
      $appUpdateBanner.Visibility = [System.Windows.Visibility]::Collapsed
    }
  })
}
if ($appUpdateNotesBtn) {
  $appUpdateNotesBtn.Add_Click({
    $url = if ($script:latestUpdateInfo -and $script:latestUpdateInfo.ReleasePageUrl) {
      [string]$script:latestUpdateInfo.ReleasePageUrl
    } else {
      'https://github.com/workanhlaptrinh123/installer_emtroly/releases/latest'
    }
    if (Test-EmTroLyTrustedGitHubUrl -Url $url -AllowLoopback $false) {
      try { Start-Process -FilePath $url | Out-Null } catch { }
    }
  })
}

if ($dashBackToSetupBtn) { $dashBackToSetupBtn.Add_Click({ Exit-InstalledEmTroLyMode }) }
$dashOpenWebBtn.Add_Click({
  if ($script:gatewayDashboardUrl) {
    Start-Process -FilePath $script:gatewayDashboardUrl | Out-Null
  }
})
$dashRefreshBtn.Add_Click({
  Start-LiveZaloStatusSync -Force
  Update-DashboardCards
})
$dashRestartBtn.Add_Click({
  $dashNow = if (Get-Command Get-EmTroLyLiveDashboardStatus -ErrorAction SilentlyContinue) { Get-EmTroLyLiveDashboardStatus } else { $null }
  if ($dashNow -and $dashNow.PSObject.Properties['OpenClawNeedsUpgrade'] -and $dashNow.OpenClawNeedsUpgrade) {
    Start-ManageAction 'upgrade-openclaw'
  } else {
    Start-ManageAction 'health-restart'
  }
})
$dashEditConfigBtn.Add_Click({ Set-NavActive 'config' })
$dashZaloQrBtn.Add_Click({ Start-ZaloQrLoginSession })
$dashZaloBtn.Add_Click({ Start-ManageAction 'install-zalo' })
$dashCodexRepairBtn.Add_Click({ Start-ManageAction 'reinstall-codex' })
$dashOpenCodexBtn.Add_Click({ Set-NavActive 'codex' })
$dashAutoHealBtn.Add_Click({ Start-ManageAction 'auto-heal' })
$dashExportBtn.Add_Click({ Invoke-ExportSupportReportAction })

$diagAutoHealBtn.Add_Click({ Start-ManageAction 'auto-heal' })
$diagRestartBtn.Add_Click({ Start-ManageAction 'health-restart' })
$diagZaloQrBtn.Add_Click({ Start-ZaloQrLoginSession })
$diagZaloBtn.Add_Click({ Start-ManageAction 'install-zalo' })

$sidebarZaloPill.Add_MouseLeftButtonUp({
  if (-not $script:installRunning -and -not $script:retryEditor) {
    Start-ZaloQrLoginSession
  }
})
$headerZaloBadge.Add_MouseLeftButtonUp({
  if (-not $script:installRunning -and -not $script:retryEditor) {
    Show-ZaloConnectedView
  }
})

$zaloSkillCatalogBtn = Get-Ui 'ZaloSkillCatalogBtn'
$zaloSkillCatalogBtn.Add_Click({
  $catalogPath = Join-Path $PayloadRoot 'native\skills\core-openclaw-zalo\github-skills.json'
  $menu = New-Object System.Windows.Controls.ContextMenu
  $menu.PlacementTarget = $zaloSkillCatalogBtn
  $menu.Placement = 'Bottom'
  $applyZaloItem = New-Object System.Windows.Controls.MenuItem
  $applyZaloItem.Header = '⚡ Áp dụng & Đồng bộ trọn bộ Skill Zalo ngay (1 chạm)'
  $applyZaloItem.FontWeight = [System.Windows.FontWeights]::Bold
  $applyZaloItem.Add_Click({ Apply-EmTroLySkillPackUi -PackId 'skill-pack-zalo' -DisplayName 'Bộ Kỹ Năng Zalo Toàn Diện' })
  [void]$menu.Items.Add($applyZaloItem)
  $syncGhZaloItem = New-Object System.Windows.Controls.MenuItem
  $syncGhZaloItem.Header = '↻ Cập nhật Kho Skill mới nhất từ GitHub (nhuanlaptrinh/skills)'
  $syncGhZaloItem.Add_Click({ Sync-EmTroLySkillsFromGitHubUi })
  [void]$menu.Items.Add($syncGhZaloItem)
  $openSkillStoreItem = New-Object System.Windows.Controls.MenuItem
  $openSkillStoreItem.Header = 'Mở Kho Skill Khách Hàng (93 kỹ năng)...'
  $openSkillStoreItem.Add_Click({ Set-NavActive 'skills' })
  [void]$menu.Items.Add($openSkillStoreItem)
  [void]$menu.Items.Add((New-Object System.Windows.Controls.Separator))
  try {
    $skills = Get-Content -LiteralPath $catalogPath -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($skill in $skills) {
      $url = [string]$skill.source
      $commit = [string]$skill.commit
      if ($url -cnotmatch '^https://github\.com/nhuanlaptrinh/skills/tree/main/[a-z0-9-]+$' -or $commit -cnotmatch '^[a-f0-9]{40}$') { continue }
      $item = New-Object System.Windows.Controls.MenuItem
      $item.Header = ([string]$skill.id + ' · ' + $commit.Substring(0, 8))
      $item.ToolTip = [string]$skill.rule
      $item.Tag = $url
      $item.Add_Click({ param($sender, $eventArgs) Start-Process ([string]$sender.Tag) })
      [void]$menu.Items.Add($item)
    }
  } catch { }
  if ($menu.Items.Count -eq 0) {
    $item = New-Object System.Windows.Controls.MenuItem
    $item.Header = 'Không tải được kho skill Zalo'
    $item.IsEnabled = $false
    [void]$menu.Items.Add($item)
  }
  $zaloSkillCatalogBtn.ContextMenu = $menu
  $menu.IsOpen = $true
})
$zaloQrRefreshBtn.Add_Click({ Start-ZaloQrLoginSession -ForceNewQr })
$zaloQrBackBtn.Add_Click({
  Stop-ZaloQrSession
  Set-NavActive 'home'
})
$diagCodexBtn.Add_Click({ Start-ManageAction 'reinstall-codex' })
$diagUninstallBtn.Add_Click({
  if ($script:installRunning -or $script:retryEditor) { return }
  $confirmUn = [System.Windows.MessageBox]::Show(
    $window,
    "Bạn có chắc chắn muốn dừng Gateway, sao lưu cấu hình (openclaw.json) và gỡ sạch thư mục Em Trợ Lý (OpenClaw) để cài lại từ đầu không?`n`n(Lưu ý: Antigravity IDE & Codex CLI vẫn được giữ nguyên để lần cài lại diễn ra siêu nhanh!)",
    'Xác nhận gỡ trợ lý để cài lại',
    [System.Windows.MessageBoxButton]::YesNo,
    [System.Windows.MessageBoxImage]::Warning
  )
  if ($confirmUn -eq [System.Windows.MessageBoxResult]::Yes) {
    Start-ManageAction 'uninstall-instance'
  }
})
$diagExportBtn.Add_Click({ Invoke-ExportSupportReportAction })
$diagShortcutBtn.Add_Click({
  $sc = Install-EmTroLyAppShortcut -PayloadRoot $PayloadRoot
  if ($sc.Created) {
    Show-Info "Đã tạo lối tắt Em Trợ Lý trên Desktop:`n$($sc.Path)" 'Tạo lối tắt thành công'
  } else {
    Show-Error 'Chưa tìm thấy tệp ứng dụng để tạo lối tắt trên Desktop.'
  }
})
$openChangeLicensePrompt = {
  if ($script:installRunning -or $script:retryEditor) { return }
  Show-LicenseGate '' -AllowCancel
  [void]$licensePwdBox.Focus()
}
$sidebarLicensePill.Add_MouseLeftButtonUp($openChangeLicensePrompt)
$diagChangeLicenseBtn.Add_Click($openChangeLicensePrompt)
$sidebarSignOutLicenseBtn.Add_Click({ Invoke-UiLicenseSignOut })
$diagSignOutLicenseBtn.Add_Click({ Invoke-UiLicenseSignOut })
$licenseSignOutBtn.Add_Click({ Invoke-UiLicenseSignOut })
if ($sidebarResetAllBtn) { $sidebarResetAllBtn.Add_Click({ Invoke-FactoryResetPrompt }) }
if ($dashResetAllBtn) { $dashResetAllBtn.Add_Click({ Invoke-FactoryResetPrompt }) }
if ($diagResetAllBtn) { $diagResetAllBtn.Add_Click({ Invoke-FactoryResetPrompt }) }
if ($licenseResetAllBtn) { $licenseResetAllBtn.Add_Click({ Invoke-FactoryResetPrompt }) }

$modRefreshBtn.Add_Click({ [void](Update-ModularCards) })
if ($modAgyCliCard) { $modAgyCliCard.Visibility = [System.Windows.Visibility]::Collapsed }
$syncModPrimaryBtnText = {
  if ($script:currentView -eq 'modular' -and -not $script:installRunning -and $primaryActionBtn) {
    $primaryActionBtn.Content = Get-ModularPrimaryButtonText
  }
}
foreach ($chkItem in @($modCheck1, $modCheck2, $modCheckAgyCli, $modCheck3)) {
  if ($chkItem) { $chkItem.Add_Click($syncModPrimaryBtnText) }
}
$modSelectAllBtn.Add_Click({
  $modCheck1.IsChecked = $true
  $modCheck2.IsChecked = $true
  $modCheck3.IsChecked = $true
  if ($modCheckAgyCli -and $script:lastModularStatus -and -not ($script:lastModularStatus.PSObject.Properties['AntigravityCliReady'] -and $script:lastModularStatus.AntigravityCliReady)) {
    $modCheckAgyCli.IsChecked = $true
  }
  & $syncModPrimaryBtnText
})
$modInstall1Btn.Add_Click({
  $msClick = Get-EmTroLyModularStatus
  Start-ModularInstall @('codex-cli') -ForceReinstall:([bool]($msClick -and $msClick.CodexCliInstalled))
})
$modInstall2Btn.Add_Click({
  $msClick = Get-EmTroLyModularStatus
  Start-ModularInstall @('antigravity-ide') -ForceReinstall:([bool]($msClick -and $msClick.AntigravityInstalled))
})
if ($modInstallAgyCliBtn) {
  $modInstallAgyCliBtn.Add_Click({
    Start-ModularInstall @('antigravity-cli') -ForceReinstall:$true
  })
}
$modInstall3Btn.Add_Click({
  $msClick = Get-EmTroLyModularStatus
  Start-ModularInstall @('codex-extension') -ForceReinstall:([bool]($msClick -and $msClick.CodexExtensionInstalled))
})
if ($modConfig4Btn) {
  $modConfig4Btn.Add_Click({ Set-NavActive 'config' })
}
$modCheck4.Add_Click({
  $msToggle = if (Get-Command Get-EmTroLyModularStatus -ErrorAction SilentlyContinue) { Get-EmTroLyModularStatus } else { $null }
  if ($msToggle -and $msToggle.OpenClawInstalled) {
    $modOpenClawInputsBox.Visibility = [System.Windows.Visibility]::Collapsed
  } else {
    $modOpenClawInputsBox.Visibility = if ([bool]$modCheck4.IsChecked) { [System.Windows.Visibility]::Visible } else { [System.Windows.Visibility]::Collapsed }
  }
  & $syncModPrimaryBtnText
})
$modInstall4Btn.Add_Click({
  Start-ModularInstall @('openclaw')
})
$modAutoFetchBtn.Add_Click({
  $tokMod = $modTokenPwdBox.Password.Trim()
  if ([string]::IsNullOrWhiteSpace($tokMod)) {
    Show-Error 'Hãy dán Telegram Bot Token vào ô phía trên trước rồi bấm Lấy ID tự động.'
    return
  }
  $modAutoFetchBtn.IsEnabled = $false
  $modAutoFetchBtn.Content = 'Đang lấy...'
  $modTgStatusNote.Visibility = [System.Windows.Visibility]::Visible
  $modTgStatusNote.Foreground = New-Brush '#1D4ED8'
  $modTgStatusNote.Text = 'Đang đọc tin nhắn gần nhất từ Telegram Bot...'
  Start-AsyncUiTask -Params @{ HelperPath = $wizardHelperPath; Token = $tokMod } -Work {
    param($HelperPath, $Token)
    . ([ScriptBlock]::Create([IO.File]::ReadAllText($HelperPath, [System.Text.Encoding]::UTF8)))
    return (Get-TelegramIdsFromBotUpdates -TelegramToken $Token)
  } -OnComplete {
    param($res, $err)
    $modAutoFetchBtn.IsEnabled = $true
    $modAutoFetchBtn.Content = 'Lấy ID tự động'
    if ($err -or -not $res) {
      $modTgStatusNote.Foreground = New-Brush '#B91C1C'
      $modTgStatusNote.Text = 'Không lấy được ID từ Telegram. Kiểm tra kết nối mạng và Token.'
      return
    }
    if ($res.SuggestedOwnerId) { $modOwnersBox.Text = $res.SuggestedOwnerId; $ownersBox.Text = $res.SuggestedOwnerId }
    if ($res.SuggestedGroupId) { $modGroupBox.Text = $res.SuggestedGroupId; $groupBox.Text = $res.SuggestedGroupId }
    $modTgStatusNote.Foreground = if ($res.Ok) { New-Brush '#065F46' } else { New-Brush '#B91C1C' }
    $modTgStatusNote.Text = $res.Message
  }
})

$btnCopyErrorDetail.Add_Click({
  if (-not [string]::IsNullOrWhiteSpace($script:lastFullErrorReport)) {
    try {
      [System.Windows.Clipboard]::SetText($script:lastFullErrorReport)
      $btnCopyErrorDetail.Content = '✓ Đã sao chép'
    } catch { }
  }
})
$btnOpenCodexFromError.Add_Click({ Set-NavActive 'codex' })
$btnBackToSetup.Add_Click({ Set-NavActive 'home' })
$btnInstallAutoHeal.Add_Click({ Start-ManageAction 'auto-heal' $script:lastInstallErrorDetail })
$btnProgressExport.Add_Click({ Invoke-ExportSupportReportAction })

if ($modCopyErrorBtn) {
  $modCopyErrorBtn.Add_Click({
    if (-not [string]::IsNullOrWhiteSpace($script:lastFullErrorReport)) {
      try {
        [System.Windows.Clipboard]::SetText($script:lastFullErrorReport)
        $modCopyErrorBtn.Content = '✓ Đã sao chép'
      } catch { }
    }
  })
}
if ($modOpenCodexBtn) { $modOpenCodexBtn.Add_Click({ Set-NavActive 'codex' }) }
if ($modExportBtn) { $modExportBtn.Add_Click({ Invoke-ExportSupportReportAction }) }
if ($modAutoHealBtn) {
  $modAutoHealBtn.Add_Click({
    Start-ManageAction 'auto-heal' $script:lastInstallErrorDetail -Origin 'modular'
  })
}
if ($modRetryBtn) {
  $modRetryBtn.Add_Click({
    if ($script:lastModularSelected.Count -gt 0) {
      Start-ModularInstall $script:lastModularSelected -ForceReinstall:$script:lastModularForceReinstall
    }
  })
}

$codexBrowseBtn.Add_Click({
  $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
  $dialog.Description = 'Chọn thư mục bạn muốn Codex CLI chỉnh sửa hoặc kiểm tra'
  if (Test-Path -LiteralPath $codexDirBox.Text.Trim() -PathType Container) {
    $dialog.SelectedPath = $codexDirBox.Text.Trim()
  }
  if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK -and $dialog.SelectedPath) {
    $codexDirBox.Text = $dialog.SelectedPath
  }
  $dialog.Dispose()
})
$codexOpenDirBtn.Add_Click({
  $dir = $codexDirBox.Text.Trim()
  if (-not (Test-Path -LiteralPath $dir -PathType Container)) { Show-Error 'Thư mục chưa tồn tại để mở.'; return }
  Start-Process -FilePath 'explorer.exe' -ArgumentList ('"' + $dir + '"') | Out-Null
})
$codexTerminalBtn.Add_Click({
  try {
    Start-CodexInteractiveWindow -WorkspaceDir $codexDirBox.Text.Trim() -Model ([string]$modelBox.SelectedItem).Trim()
  } catch {
    Show-Error 'Không thể mở cửa sổ Codex CLI. Hãy kiểm tra thư mục đã chọn và trạng thái cài đặt Codex.'
  }
})
$presetConfigBtn.Add_Click({ $codexPromptBox.Text = 'Hãy kiểm tra cấu hình trong thư mục này và chỉnh sửa giúp tôi theo yêu cầu: '; [void]$codexPromptBox.Focus() })
$presetSkillBtn.Add_Click({ $codexPromptBox.Text = 'Hãy chỉnh sửa nội dung hướng dẫn / kỹ năng của trợ lý theo yêu cầu sau: '; [void]$codexPromptBox.Focus() })
$presetFixBtn.Add_Click({ $codexPromptBox.Text = 'Hãy kiểm tra các tệp trong thư mục này, nếu có lỗi cấu hình hoặc cú pháp thì sửa giúp tôi và tóm tắt ngắn gọn những gì đã sửa.'; [void]$codexPromptBox.Focus() })
$codexRefreshBtn.Add_Click({ [void](Update-CodexAvailability) })
$codexRunBtn.Add_Click({ Start-CodexTask })
$codexStopBtn.Add_Click({
  Stop-CodexRun
  $codexOutputBox.AppendText("`r`n[Đã gửi yêu cầu dừng lệnh Codex CLI]`r`n")
})
$codexClearBtn.Add_Click({ $codexOutputBox.Text = $codexGuideText })

$licenseShowCheck.Add_Checked({ $licenseKeyBox.UseSystemPasswordChar = $false })
$licenseShowCheck.Add_Unchecked({ $licenseKeyBox.UseSystemPasswordChar = $true })
$licenseActivateBtn.Add_Click({ Invoke-LicenseVerifyFlow -CandidateKey $licenseKeyBox.Text -IsStartupAuto $false })
$licenseExitBtn.Add_Click({
  if ($script:licenseCanDismiss -and $script:licenseVerified) {
    $script:licenseCanDismiss = $false
    $licenseKeyBox.Clear()
    $licenseGateOverlay.Visibility = [System.Windows.Visibility]::Collapsed
    return
  }
  $window.Close()
})
$licensePwdBox.Add_KeyDown({
  param($s, $e)
  if ($e.Key -eq [System.Windows.Input.Key]::Return) {
    Invoke-LicenseVerifyFlow -CandidateKey $licenseKeyBox.Text -IsStartupAuto $false
  }
})
$licensePlainBox.Add_KeyDown({
  param($s, $e)
  if ($e.Key -eq [System.Windows.Input.Key]::Return) {
    Invoke-LicenseVerifyFlow -CandidateKey $licenseKeyBox.Text -IsStartupAuto $false
  }
})

$markDraftDirty = {
  if (-not $script:draftHydrating -and -not $script:isManageMode) {
    $script:draftDirty = $true
  }
}
foreach ($tbCtrl in @($tokenPlainBox, $apiKeyPlainBox, $ownersBox, $groupBox, $assistantBox, $portBox, $qrOwnerBox, $audienceBox, $addressingBox, $styleBox)) {
  if ($tbCtrl) { $tbCtrl.Add_TextChanged($markDraftDirty) }
}
foreach ($pwCtrl in @($tokenPwdBox, $apiKeyPwdBox)) {
  if ($pwCtrl) { $pwCtrl.Add_PasswordChanged($markDraftDirty) }
}
$modelBox.Add_SelectionChanged($markDraftDirty)
foreach ($cbCtrl in @($zaloCheck, $existingEditorCheck, $fullAccessCheck)) {
  if ($cbCtrl) { $cbCtrl.Add_Click($markDraftDirty) }
}
$clearSavedDraftBtn.Add_Click({ Clear-SavedDraftAction })

$primaryActionBtn.Add_Click({ Start-Install })
$stopTaskButton.Add_Click({
  if (-not $script:installRunning) { return }
  $ans = [System.Windows.MessageBox]::Show($window, 'Bạn có muốn dừng tiến trình đang chạy không?', 'Xác nhận dừng tác vụ', [System.Windows.MessageBoxButton]::YesNo, [System.Windows.MessageBoxImage]::Question)
  if ($ans -ne [System.Windows.MessageBoxResult]::Yes) { return }
  Stop-ActiveRunner 'Đã dừng tiến trình theo yêu cầu của bạn. Bạn có thể chỉnh sửa lại thông tin hoặc bấm Thoát.'
})
$cancelButton.Add_Click({ $window.Close() })

$window.Add_Closing({
  param($sender, $e)
  if ($script:installRunning) {
    $ans = [System.Windows.MessageBox]::Show($window, 'Tiến trình đang chạy. Bạn có muốn dừng ngay tiến trình này và thoát giao diện không?', 'Xác nhận dừng và thoát', [System.Windows.MessageBoxButton]::YesNo, [System.Windows.MessageBoxImage]::Warning)
    if ($ans -ne [System.Windows.MessageBoxResult]::Yes) {
      $e.Cancel = $true
      return
    }
    Stop-ActiveRunner ''
  }
  if ($script:codexRunning) {
    $ansC = [System.Windows.MessageBox]::Show($window, 'Codex CLI đang thực hiện yêu cầu của bạn. Bạn có muốn dừng lệnh và thoát giao diện không?', 'Xác nhận dừng và thoát', [System.Windows.MessageBoxButton]::YesNo, [System.Windows.MessageBoxImage]::Question)
    if ($ansC -ne [System.Windows.MessageBoxResult]::Yes) {
      $e.Cancel = $true
      return
    }
    Stop-CodexRun
    Cleanup-CodexRun
  }
  if (-not $SmokeTest -and -not $script:isManageMode -and $script:draftDirty) {
    Save-CurrentFormDraft
  }
  Stop-ZaloQrSession
  if ($appUpdatePollTimer) { $appUpdatePollTimer.Stop() }
  Stop-StoreVideoInstall
  if ($asyncTimer) { $asyncTimer.Stop() }
  foreach ($asyncItem in @($script:asyncTasks)) {
    try { $asyncItem.Ps.Stop() } catch { }
    try { $asyncItem.Ps.Dispose() } catch { }
  }
  $script:asyncTasks.Clear()
  if ($liveSyncTimer) { $liveSyncTimer.Stop() }
  if ($script:zaloSyncProc) {
    try { if (-not $script:zaloSyncProc.HasExited) { $script:zaloSyncProc.Kill() } } catch { }
    try { $script:zaloSyncProc.Dispose() } catch { }
    $script:zaloSyncProc = $null
  }
  Cleanup-Secret
  $script:sessionApiKeyFallback = ''
  if (-not $script:retryEditor -and -not $script:installCompleted -and -not $script:relaunchingForUpdate) {
    $script:resultCode = 2
  }
})

# Initialize Mode (Pending Retry / Existing Installed / Fresh Install)
$installedSnapshot = Get-EmTroLyInstalledState
$hasExistingInstall = $installedSnapshot.OpenClawInstalled -or
  ($env:LOCALAPPDATA -and (Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA 'EmTroLy\Codex\auth.json') -PathType Leaf))

if ((Test-Path -LiteralPath $pending -PathType Leaf) -and (-not $installedSnapshot.OpenClawInstalled)) {
  Remove-Item -LiteralPath $pending -Force -ErrorAction SilentlyContinue
}
if (Test-Path -LiteralPath $pending -PathType Leaf) {
  $script:retryEditor = $true
  $script:resultCode = 3
  $coreReadyText.Visibility = [System.Windows.Visibility]::Visible
  $coreReadyText.Text = '✓ OpenClaw và Zalo đã hoàn tất ở lần cài trước.'
  $statusText.Text = 'Nhập khóa API bên dưới và bấm Thử lại bước Codex để hoàn tất.'
  $retryEditorPanel.Visibility = [System.Windows.Visibility]::Visible
  Set-NavActive 'progress'
} elseif ($installedSnapshot.OpenClawInstalled) {
  Apply-ManageModeUI
  if ($CodexMode) { Set-NavActive 'codex' } else { Set-NavActive 'home' }
} elseif ($CodexMode -or $hasExistingInstall) {
  $script:resultCode = 0
  $script:installCompleted = $true
  [void](Apply-SavedSetupDraft)
  Set-NavActive 'codex'
} else {
  [void](Apply-SavedSetupDraft)
  Set-NavActive 'home'
}

[void](Update-CodexAvailability)
if ($SmokeTest) {
  $window.Close()
  $script:resultCode = 0
  exit 0
}

# One-time per-machine activation: if already activated on this PC, unlock immediately BEFORE rendering (zero prompt / zero delay)
$savedLicOnStartup = if (Get-Command Get-EmTroLySavedLicenseKey -ErrorAction SilentlyContinue) { Get-EmTroLySavedLicenseKey } else { '' }
if (-not [string]::IsNullOrWhiteSpace($savedLicOnStartup)) {
  Unlock-LicenseGate $savedLicOnStartup -SkipSave
} else {
  Show-LicenseGate ''
}

$window.Add_ContentRendered({
  $window.Activate()
  if (-not $SmokeTest -and -not $script:licenseVerified) {
    [void]$licensePwdBox.Focus()
  }
  if (-not $SmokeTest -and $env:EMTROLY_DISABLE_AUTO_UPDATE_CHECK -ne '1') {
    Start-AppUpdateCheck
  }
  if (-not $SmokeTest) {
    if (Get-Command Sync-OpenClawUpdateUiIndicators -ErrorAction SilentlyContinue) { Sync-OpenClawUpdateUiIndicators }
    if (Get-Command Invoke-StartupAutoOpenClawUpgradeIfNeeded -ErrorAction SilentlyContinue) { Invoke-StartupAutoOpenClawUpgradeIfNeeded }
  }
})
try {
  [void]$window.ShowDialog()
} finally {
  Stop-ZaloQrSession
  Stop-CodexRun
  Cleanup-CodexRun
  Cleanup-Secret
  if ($script:detachedPayloadDir -and (Test-Path -LiteralPath $script:detachedPayloadDir)) {
    Remove-Item -LiteralPath $script:detachedPayloadDir -Recurse -Force -ErrorAction SilentlyContinue
    $script:detachedPayloadDir = $null
  }
  if ($script:singleInstanceMutex) {
    try { $script:singleInstanceMutex.ReleaseMutex() } catch { }
    try { $script:singleInstanceMutex.Dispose() } catch { }
    $script:singleInstanceMutex = $null
  }
}
exit $script:resultCode
