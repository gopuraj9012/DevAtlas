<%@ Page Title="Contact us" Language="C#" MasterPageFile="~/Site.Master" AutoEventWireup="true" CodeBehind="Contact.aspx.cs" Inherits="Shop.WebForms.Contact" %>
<asp:Content ID="Head" ContentPlaceHolderID="HeadContent" runat="server">
    <meta name="description" content="Contact the shop" />
</asp:Content>
<asp:Content ID="Body" ContentPlaceHolderID="MainContent" runat="server">
    <h2>Contact us</h2>
    <asp:ValidationSummary ID="vs" runat="server" />
    <asp:Panel ID="pnlForm" runat="server" DefaultButton="btnSend">
        <asp:Label ID="lblName" runat="server" AssociatedControlID="txtName" Text="Name" />
        <asp:TextBox ID="txtName" runat="server" MaxLength="80" />
        <asp:RequiredFieldValidator ID="rfvName" runat="server" ControlToValidate="txtName" ErrorMessage="Name is required." />
        <asp:TextBox ID="txtEmail" runat="server" TextMode="Email" />
        <asp:RegularExpressionValidator ID="revEmail" runat="server" ControlToValidate="txtEmail" ValidationExpression="^[^@\s]+@[^@\s]+$" ErrorMessage="Enter a valid email." />
        <asp:TextBox ID="txtAge" runat="server" />
        <asp:RangeValidator ID="rvAge" runat="server" ControlToValidate="txtAge" MinimumValue="18" MaximumValue="120" Type="Integer" ErrorMessage="Age must be 18 to 120." />
        <asp:DropDownList ID="ddlTopic" runat="server">
            <asp:ListItem Value="order" Text="An order" />
            <asp:ListItem Value="other">Something else</asp:ListItem>
        </asp:DropDownList>
        <asp:TextBox ID="txtMessage" runat="server" TextMode="MultiLine" Rows="5" />
        <asp:CheckBox ID="chkCopy" runat="server" Text="Send me a copy" />
        <asp:HiddenField ID="hfSource" runat="server" Value="web" />
        <asp:Button ID="btnSend" runat="server" Text="Send" OnClick="btnSend_Click" CssClass="btn" />
        <asp:LinkButton ID="lnkClear" runat="server" OnClick="lnkClear_Click" CausesValidation="false">Clear</asp:LinkButton>
    </asp:Panel>
    <asp:PlaceHolder ID="phThanks" runat="server" Visible="false">
        <p class="thanks">Thanks, <asp:Literal ID="litName" runat="server" />. We will reply soon.</p>
    </asp:PlaceHolder>
    <div id="divHelp" runat="server" class="help">Call us on <%= ConfigurationManager.AppSettings["Phone"] %>.</div>
</asp:Content>
