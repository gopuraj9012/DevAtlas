<%@ Page Language="C#" AutoEventWireup="true" CodeBehind="SalesReport.aspx.cs" Inherits="Shop.Web.SalesReport" %>
<%@ Register Assembly="Microsoft.ReportViewer.WebForms" Namespace="Microsoft.Reporting.WebForms" TagPrefix="rsweb" %>
<%@ Register Assembly="CrystalDecisions.Web" Namespace="CrystalDecisions.Web" TagPrefix="CR" %>
<html>
<body>
  <form id="form1" runat="server">
    <asp:ScriptManager ID="sm" runat="server" />
    <rsweb:ReportViewer ID="rvSales" runat="server" Width="100%">
      <LocalReport ReportPath="Reports\Sales.rdlc">
        <DataSources>
          <rsweb:ReportDataSource DataSourceId="odsSales" Name="SalesData" />
        </DataSources>
      </LocalReport>
    </rsweb:ReportViewer>
    <asp:ObjectDataSource ID="odsSales" runat="server" TypeName="Shop.Data.SalesRepository" SelectMethod="GetSales" />
    <CR:CrystalReportSource ID="crsPacking" runat="server">
      <Report FileName="Reports\Packing.rpt" />
    </CR:CrystalReportSource>
    <CR:CrystalReportViewer ID="crvPacking" runat="server" ReportSourceID="crsPacking" />
  </form>
</body>
</html>
