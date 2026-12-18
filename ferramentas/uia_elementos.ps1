# Lista os elementos visíveis da tela pela acessibilidade do Windows (UI
# Automation), em JSON: nome, tipo e posição (pixels da tela) de cada botão,
# item de lista, aba etc. Usado por clique.py pra achar o que clicar com
# posição exata, sem depender de modelo de visão.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File ferramentas\uia_elementos.ps1

Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
# Sem isso o PowerShell (que não é "DPI aware") devolveria posições
# reduzidas em tela com escala de 125%/150%.
Add-Type -Namespace Sofos -Name Dpi -MemberDefinition '[System.Runtime.InteropServices.DllImport("user32.dll")] public static extern bool SetProcessDPIAware();'
[void][Sofos.Dpi]::SetProcessDPIAware()
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$tipos = 'Button', 'ListItem', 'MenuItem', 'TabItem', 'Hyperlink', 'CheckBox', 'RadioButton',
         'ComboBox', 'Edit', 'TreeItem', 'SplitButton', 'DataItem', 'Text', 'Image'
Add-Type -AssemblyName System.Windows.Forms
$tela = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds

$raiz = [System.Windows.Automation.AutomationElement]::RootElement
$verdadeiro = [System.Windows.Automation.Condition]::TrueCondition
# Janela por janela (e não a árvore inteira de uma vez) pra saber de qual
# janela de topo cada elemento é: "janela" = hwnd dela, que o clique.py
# compara com a janela que está de fato na frente daquele ponto (elemento de
# uma janela tapada por outra não pode ser clicado).
$itens = foreach ($w in $raiz.FindAll([System.Windows.Automation.TreeScope]::Children, $verdadeiro)) {
    $hwnd = 0
    try { $hwnd = [int64]$w.Current.NativeWindowHandle } catch { }
    foreach ($e in $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, $verdadeiro)) {
        [pscustomobject]@{ e = $e; janela = $hwnd }
    }
}
$ordem = -1
# "ordem" = posição na lista; as janelas vêm da mais à frente pra mais ao
# fundo, então menor ordem = mais visível (desempate no clique.py).
$saida = foreach ($item in $itens) {
    $ordem++
    $e = $item.e
    try {
        $c = $e.Current
        $nome = $c.Name
        if (-not $nome -or $c.IsOffscreen) { continue }
        $tipo = $c.ControlType.ProgrammaticName.Replace('ControlType.', '')
        if ($tipos -notcontains $tipo) { continue }
        $r = $c.BoundingRectangle
        if ($r.IsEmpty -or $r.Width -lt 2 -or $r.Height -lt 2) { continue }
        $cx = [int]($r.X + $r.Width / 2); $cy = [int]($r.Y + $r.Height / 2)
        if ($cx -lt 0 -or $cy -lt 0 -or $cx -ge $tela.Width -or $cy -ge $tela.Height) { continue }
        [pscustomobject]@{ nome = $nome; tipo = $tipo; x = $cx; y = $cy; l = [int]$r.Width; a = [int]$r.Height; ativo = [bool]$c.IsEnabled; ordem = $ordem; janela = $item.janela }
    } catch { }
}
@($saida) | ConvertTo-Json -Compress
