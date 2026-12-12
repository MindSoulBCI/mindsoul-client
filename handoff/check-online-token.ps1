param([string]$BaseUrl='https://mindsoul.cn')
$ErrorActionPreference='Stop'
[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12
$BaseUrl=$BaseUrl.TrimEnd('/')
if(([Uri]$BaseUrl).Scheme -ne 'https'){throw 'Use the HTTPS production address.'}
$results=New-Object System.Collections.Generic.List[object]
$headers=@{}
function Check([string]$Name,[string]$Method,[string]$Path,$Body=$null){
    try {
        $args=@{Uri=($BaseUrl+$Path);Method=$Method;Headers=$headers;TimeoutSec=90;MaximumRedirection=0;ErrorAction='Stop'}
        if($null -ne $Body){$args.ContentType='application/json; charset=utf-8';$args.Body=[Text.Encoding]::UTF8.GetBytes(($Body|ConvertTo-Json -Depth 8 -Compress))}
        $r=Invoke-RestMethod @args
        if($r.PSObject.Properties.Name -contains 'code'){
            if([int]$r.code -ne 200){throw "API code $($r.code)"}
            $r=$r.data
        }
        return $r
    } catch {
        $message='Request failed'
        if($_.Exception.Response){$message='HTTP '+[int]$_.Exception.Response.StatusCode}
        elseif($_.Exception.Message -like 'API code *'){$message=$_.Exception.Message}
        $results.Add([pscustomobject]@{check=$Name;ok=$false;detail=$message})
        Write-Host "[$Name] FAIL: $message" -ForegroundColor Yellow
        return $null
    }
}
function Pass([string]$Name,[bool]$Ok,[string]$Detail){
    $results.Add([pscustomobject]@{check=$Name;ok=$Ok;detail=$Detail})
    if($Ok){Write-Host "[$Name] OK: $Detail" -ForegroundColor Green}else{Write-Host "[$Name] CHECK: $Detail" -ForegroundColor Yellow}
}
Write-Host 'Mindsoul online connection check (no inference and no Token debit).'
Write-Host "Server: $BaseUrl"
Write-Host 'Enter the same login name/email used by the desktop. Credentials stay in this process.'
$loginName=Read-Host 'Login name/email (Enter skips authenticated checks)'
$jwt=$null
try {
    if($loginName){
        $secret=Read-Host 'Password' -AsSecureString
        $bstr=[Runtime.InteropServices.Marshal]::SecureStringToBSTR($secret)
        try {
            $plain=[Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
            $login=Check 'login' 'POST' '/api/user/auth/login' @{username=$loginName;password=$plain}
        } finally {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
            $plain=$null;$secret=$null
        }
        if($null -ne $login -and $login.token){
            $jwt=[string]$login.token;$headers.Authorization='Bearer '+$jwt
            $login=$null
            Pass 'login' $true 'Authenticated; token is not saved.'
            $wallet=Check 'wallet' 'POST' '/api/brain-token/wallet' @{}
            if($null -ne $wallet){
                if(!($wallet.PSObject.Properties.Name -contains 'billingEnabled')){Pass 'billing-contract' $false 'Wallet response lacks billingEnabled; verify backend version and API route.'}
                else {Pass 'billing-enabled' ($wallet.billingEnabled -eq $true) ('billingEnabled='+[string]$wallet.billingEnabled+'; false requires server configuration and restart.')}
                Pass 'balance-positive' ([decimal]$wallet.balance -gt 0) 'Balance checked; amount is not written to report.'
            }
            $diag=Check 'usage-diagnostics' 'GET' '/api/brain-token/model-usage/status'
            if($null -ne $diag){
                Pass 'usage-schema' ($diag.receiptSchemaReady -eq $true) 'brain_model_usage columns queried without reading user records.'
                Pass 'meter-health' ($diag.meterReachable -eq $true) 'Read-only meter health from backend runtime.'
                Pass 'meter-real-billing-declaration' ($diag.meterDeclaresRealBilling -eq $true) 'False needs review of formal metering policy; TCP/HTTP success alone does not prove settlement.'
            }
            $history=Check 'usage-history' 'GET' '/api/brain-token/model-usage/history'
            if($null -ne $history){Pass 'usage-history' $true 'Usage table query succeeded.'}
            $devices=Check 'device-catalog' 'GET' '/api/client/devices'
            if($null -ne $devices){Pass 'device-catalog' $true 'Catalog reachable; physical connection is checked in the desktop.'}
        } else {Write-Host 'Login was not confirmed. Catalog route will be checked anonymously.'}
    }
    $models=Check 'model-catalog' 'GET' '/v1/models'
    if($null -ne $models){
        if(!($models.PSObject.Properties.Name -contains 'models')){Pass 'model-catalog' $false 'Unexpected response; check /v1/ routing.'}
        else {
            Pass 'model-catalog' $true 'Authenticated model catalog route is available.'
            foreach($m in $models.models){Pass ('model-'+[string]$m.id) ($m.ready -eq $true) ('ready='+[string]$m.ready)}
        }
    }
} finally {
    $headers.Clear();$jwt=$null;$login=$null;$wallet=$null;$history=$null;$loginName=$null
    $folder=Join-Path (Split-Path -Parent $PSScriptRoot) 'handoff-logs'
    New-Item -ItemType Directory -Force -Path $folder | Out-Null
    $report=Join-Path $folder ('Online-Token-Check-'+(Get-Date -Format yyyyMMdd-HHmmss)+'.json')
    [pscustomobject]@{checkedAt=(Get-Date -Format o);server=$BaseUrl;inferencePerformed=$false;debitRequested=$false;checks=@($results.ToArray())}|ConvertTo-Json -Depth 6|Set-Content -Encoding UTF8 $report
    Write-Host "Report: $report"
    Write-Host 'Passing these checks confirms prerequisites only. Verify one real model window and its debit receipt separately.'
}
