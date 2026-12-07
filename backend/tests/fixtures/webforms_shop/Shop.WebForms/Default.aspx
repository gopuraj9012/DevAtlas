<%@ Page Title="Home" Language="C#" MasterPageFile="~/Site.Master" AutoEventWireup="true" CodeBehind="Default.aspx.cs" Inherits="Shop.WebForms._Default" %>
<asp:Content ID="Body" ContentPlaceHolderID="MainContent" runat="server">
    <h1>Welcome</h1>
    <p>Today is <asp:Label ID="lblToday" runat="server" />.</p>
    <asp:Image ID="imgBanner" runat="server" ImageUrl="~/Content/banner.png" AlternateText="Banner" />
</asp:Content>
